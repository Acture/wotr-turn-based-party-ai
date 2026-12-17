"""Prepare an existing GitHub release ZIP for a separately approved Nexus upload."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import uuid
import zipfile
from pathlib import Path, PurePosixPath

MOD: str = "TurnBasedPartyAI"
# Suffixes and folders the repository refuses to publish. The mod DLL is the one exception.
GAME_SUFFIXES: frozenset[str] = frozenset(
	{
		".pdb",
		".mdb",
		".exe",
		".so",
		".dylib",
		".assets",
		".bundle",
		".ress",
		".resource",
		".zks",
		".zip",
		".7z",
		".rar",
		".nupkg",
	}
)
FORBIDDEN_PARTS: frozenset[str] = frozenset({"bin", "obj", "wrath_data", "saves", "localization"})
UPLOAD_FIELDS: frozenset[str] = frozenset(
	{"version", "filename", "asset_id", "size", "sha256", "release_url", "changelog"}
)
TARGET: re.Pattern[str] = re.compile(r'<Target\s+Name="PackageMod\b"[^>]*>.*?</Target>', re.DOTALL)
STAGE_DIR: re.Pattern[str] = re.compile(r"<StageDir>([^<]+)</StageDir>")
COPY_SOURCES: re.Pattern[str] = re.compile(
	r'<Copy\s+SourceFiles="([^"]+)"\s+DestinationFolder="\$\(StageDir\)"\s*/>'
)
ZIP_SOURCE: re.Pattern[str] = re.compile(r'<ZipDirectory\s+SourceDirectory="([^"]+)"')
INFO_ITEM: re.Pattern[str] = re.compile(
	r'<None\s+Include="Info\.json"\s+CopyToOutputDirectory="PreserveNewest"\s*/>'
)


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
	result: dict[str, object] = {}
	for key, value in pairs:
		if key in result:
			raise ValueError(f"duplicate JSON key: {key}")
		result[key] = value
	return result


def parse_json(data: str | bytes) -> object:
	text: str = data.decode("utf-8-sig") if isinstance(data, bytes) else data
	return json.loads(text, object_pairs_hook=unique_object)


def project_property(project: str, name: str) -> str | None:
	match: re.Match[str] | None = re.search(rf"<{name}>([^<]*)</{name}>", project)
	return match[1].strip() if match else None


def version_from_tag(tag: str) -> str:
	version: str = tag.removeprefix("v")
	parts: list[str] = version.split(".")
	if len(parts) != 3 or not all(
		part.isascii() and part.isdigit() and str(int(part)) == part for part in parts
	):
		raise ValueError("Release tag must be X.Y.Z or vX.Y.Z with numeric version components.")
	return version


def release_url(repository: str, tag: str) -> str:
	parts: list[str] = repository.split("/")
	if len(parts) != 2 or not all(_repository_part(part) for part in parts):
		raise ValueError("Repository must be owner/name.")
	return f"https://github.com/{repository}/releases/tag/{tag}"


def _repository_part(part: str) -> bool:
	return (
		bool(part)
		and part not in {".", ".."}
		and all(char.isascii() and (char.isalnum() or char in "-_.") for char in part)
	)


def positive_int(value: object) -> bool:
	"""True for a positive int. Bool is an int subclass and is rejected."""
	if isinstance(value, bool) or not isinstance(value, int):
		return False
	return value > 0


def valid_digest(value: object) -> bool:
	return (
		isinstance(value, str)
		and len(value) == 64
		and all(char in "0123456789abcdef" for char in value)
	)


def file_digest(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as stream:
		for block in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(block)
	return digest.hexdigest()


def inspect_release(metadata: object, tag: str, repository: str) -> dict[str, object]:
	version: str = version_from_tag(tag)
	url: str = release_url(repository, tag)
	if not isinstance(metadata, dict):
		raise ValueError("GitHub release metadata must be an object.")
	if metadata.get("tag_name") != tag or metadata.get("html_url") != url:
		raise ValueError(
			"GitHub release tag or repository URL does not match the requested release."
		)
	published: object = metadata.get("published_at")
	if (
		metadata.get("draft") is not False
		or not isinstance(published, str)
		or not published.strip()
	):
		raise ValueError("GitHub release must be published, not a draft.")
	filename: str = f"{MOD}-{version}.zip"
	assets: object = metadata.get("assets")
	if not isinstance(assets, list) or not all(isinstance(asset, dict) for asset in assets):
		raise ValueError("GitHub release assets must be a list of objects.")
	matches: list[dict[str, object]] = [asset for asset in assets if asset.get("name") == filename]
	if len(matches) != 1 or matches[0].get("state") != "uploaded":
		raise ValueError(f"Release must contain exactly one uploaded ZIP asset named {filename}.")
	asset: dict[str, object] = matches[0]
	digest: object = asset.get("digest")
	if (
		not isinstance(digest, str)
		or not digest.startswith("sha256:")
		or not valid_digest(digest[7:])
	):
		raise ValueError("GitHub asset must provide a valid SHA-256 digest.")
	if not positive_int(asset.get("id")) or not positive_int(asset.get("size")):
		raise ValueError("GitHub asset ID and size must be positive integers.")
	return {
		"version": version,
		"filename": filename,
		"asset_id": asset["id"],
		"size": asset["size"],
		"sha256": digest[7:],
		"release_url": url,
	}


def changelog_section(path: Path, version: str) -> str:
	"""The tagged CHANGELOG.md section whose heading version is exactly `version`."""
	lines: list[str] = path.read_text(encoding="utf-8-sig").splitlines()
	section: int | None = None
	index: int = 0
	for index, line in enumerate(lines):
		if not line.startswith("## "):
			continue
		if section is not None:
			break
		heading: list[str] = line.split(maxsplit=2)
		if len(heading) >= 2 and heading[1] == version:
			section = index
	else:
		index = len(lines)
	if section is None or not any(line.strip() for line in lines[section + 1 : index]):
		raise ValueError(f"No nonempty changelog section for {version} in {path.name}.")
	return "\n".join(lines[section:index]).strip()


def mod_project(source_root: Path) -> Path:
	projects: list[Path] = sorted((source_root / "src").glob("*/*.csproj"))
	if len(projects) != 1:
		raise ValueError(f"Expected one project under src/, found {len(projects)}.")
	return projects[0]


def expected_zip_entries(project: str, project_dir: str) -> frozenset[str]:
	"""ZIP paths PackageMod produces: the stage folder, the built DLL, and Info.json.

	ZipDirectory packs $(StageDir)\\.., and the copy into StageDir is $(TargetPath) plus
	$(OutDir)Info.json. Info.json reaches the output only as the unchanged project file.
	Any other packaging shape is refused instead of guessed.
	"""
	found: re.Match[str] | None = TARGET.search(project)
	if found is None:
		raise ValueError("The project has no PackageMod target.")
	target: str = found.group(0)
	stages: list[str] = STAGE_DIR.findall(target)
	copies: list[str] = COPY_SOURCES.findall(target)
	zips: list[str] = ZIP_SOURCE.findall(target)
	if len(stages) != 1 or len(copies) != 1 or len(zips) != 1:
		raise ValueError("PackageMod must stage one folder, copy one list, and zip it once.")
	folder: str = stages[0].strip().replace("\\", "/").rstrip("/").split("/")[-1]
	assembly: str | None = project_property(project, "AssemblyName")
	if (
		not folder
		or folder in {".", ".."}
		or folder.startswith("$(")
		or assembly != folder
		or folder != project_dir
		or not re.fullmatch(r"[A-Za-z0-9.]+", folder)
	):
		raise ValueError(
			"PackageMod StageDir folder must match the project directory and AssemblyName."
		)
	sources: list[str] = [part.strip() for part in copies[0].split(";") if part.strip()]
	if sources != ["$(TargetPath)", "$(OutDir)Info.json"]:
		raise ValueError(
			"PackageMod must copy only $(TargetPath) and $(OutDir)Info.json into StageDir."
		)
	if zips[0] != "$(StageDir)\\..":
		raise ValueError("PackageMod must zip $(StageDir)\\.. so the mod folder is inside the ZIP.")
	if not INFO_ITEM.search(project):
		raise ValueError("Info.json must be copied to the build output without transformation.")
	return frozenset({f"{folder}/{folder}.dll", f"{folder}/Info.json"})


def zip_entry_error(name: str, mod_dll: str) -> str | None:
	parts: list[str] = name.split("/")
	if (
		"\\" in name
		or name.startswith("/")
		or any(part in {"", ".", ".."} or ":" in part for part in parts)
	):
		return f"unsafe ZIP path: {name}"
	suffix: str = PurePosixPath(name).suffix.casefold()
	if suffix == ".dll" and name != mod_dll:
		return f"game or extra assembly in ZIP: {name}"
	if suffix in GAME_SUFFIXES:
		return f"game file or build output in ZIP: {name}"
	folded: tuple[str, ...] = tuple(part.casefold() for part in parts)
	if any(part in FORBIDDEN_PARTS for part in folded):
		return f"build output, localization or save in ZIP: {name}"
	return None


def check_package(package: Path, source_root: Path, version: str) -> None:
	project_path: Path = mod_project(source_root)
	project: str = project_path.read_text(encoding="utf-8")
	expected: frozenset[str] = expected_zip_entries(project, project_path.parent.name)
	mod_dll: str = f"{project_path.parent.name}/{project_path.parent.name}.dll"
	info_entry: str = f"{project_path.parent.name}/Info.json"
	with zipfile.ZipFile(package) as archive:
		names: list[str] = archive.namelist()
		for name in names:
			error: str | None = zip_entry_error(name, mod_dll)
			if error:
				raise ValueError(error)
		if len(names) != len(set(names)) or set(names) != expected:
			raise ValueError(f"ZIP must contain exactly {sorted(expected)}, not {sorted(names)}.")
		source_info: bytes = (project_path.parent / "Info.json").read_bytes()
		if archive.read(info_entry) != source_info:
			raise ValueError("ZIP Info.json does not match the tagged Info.json.")
		if not archive.read(mod_dll):
			raise ValueError("Packaged mod DLL is empty.")
	parsed: object = parse_json(source_info)
	if not isinstance(parsed, dict) or parsed.get("Version") != version:
		raise ValueError("Tagged Info.json version does not match the release.")
	if project_property(project, "Version") != version:
		raise ValueError("Tagged project Version does not match the release.")


def verify_package(package: Path, manifest: dict[str, object], expected_sha256: str) -> None:
	if package.name != manifest.get("filename"):
		raise ValueError("Package filename does not match the release ZIP.")
	if not valid_digest(expected_sha256) or manifest.get("sha256") != expected_sha256:
		raise ValueError("Prepared SHA-256 does not match the expected SHA-256.")
	size: object = manifest.get("size")
	if type(size) is not int or package.stat().st_size != size:
		raise ValueError("ZIP size does not match the GitHub release asset.")
	if file_digest(package) != expected_sha256:
		raise ValueError("ZIP SHA-256 does not match the GitHub release asset.")


def prepare_release(
	metadata: object,
	tag: str,
	repository: str,
	source_root: Path,
	package: Path,
	output_directory: Path,
) -> dict[str, object]:
	manifest: dict[str, object] = inspect_release(metadata, tag, repository)
	verify_package(package, manifest, str(manifest["sha256"]))
	version: str = str(manifest["version"])
	check_package(package, source_root, version)
	manifest["changelog"] = changelog_section(source_root / "CHANGELOG.md", version)
	if output_directory.exists() and any(output_directory.iterdir()):
		raise ValueError("Preparation output directory must be empty.")
	output_directory.mkdir(parents=True, exist_ok=True)
	shutil.copyfile(package, output_directory / str(manifest["filename"]))
	(output_directory / "nexus-upload.json").write_text(
		json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
		encoding="utf-8",
	)
	return manifest


def upload_inputs(
	directory: Path, tag: str, repository: str, expected_sha256: str
) -> dict[str, object]:
	parsed: object = parse_json((directory / "nexus-upload.json").read_bytes())
	version: str = version_from_tag(tag)
	if not isinstance(parsed, dict) or set(parsed) != UPLOAD_FIELDS:
		raise ValueError("Prepared manifest must contain exactly the expected upload fields.")
	manifest: dict[str, object] = parsed
	filename: str = f"{MOD}-{version}.zip"
	if manifest.get("filename") != filename:
		raise ValueError("Prepared filename does not match the requested release ZIP.")
	if manifest.get("version") != version or manifest.get("release_url") != release_url(
		repository, tag
	):
		raise ValueError("Prepared release version or URL does not match.")
	changelog: object = manifest.get("changelog")
	if not isinstance(changelog, str) or not changelog.strip():
		raise ValueError("Prepared changelog is missing.")
	package: Path = (directory / filename).resolve()
	if package.parent != directory.resolve():
		raise ValueError("Prepared ZIP must stay inside the preparation directory.")
	verify_package(package, manifest, expected_sha256)
	return {**manifest, "package_path": str(package)}


def require_reviewers(environment: object) -> None:
	rules: object = environment.get("protection_rules") if isinstance(environment, dict) else None
	if not isinstance(rules, list) or not all(isinstance(rule, dict) for rule in rules):
		raise ValueError("Environment metadata must list its reviewer protection rules.")
	if not any(
		rule.get("type") == "required_reviewers"
		and isinstance(rule.get("reviewers"), list)
		and rule["reviewers"]
		for rule in rules
	):
		raise ValueError(
			"Configure required reviewers on the nexus-publish environment before uploading."
		)


def write_outputs(path: Path, values: dict[str, object]) -> None:
	with path.open("a", encoding="utf-8") as output:
		for name, raw in values.items():
			value: str = str(raw)
			if "\n" not in value and "\r" not in value:
				output.write(f"{name}={value}\n")
				continue
			delimiter: str = uuid.uuid4().hex
			while delimiter in value.splitlines():
				delimiter = uuid.uuid4().hex
			output.write(f"{name}<<{delimiter}\n{value}\n{delimiter}\n")


def _command_parsers(parser: argparse.ArgumentParser) -> None:
	commands = parser.add_subparsers(dest="command", required=True)
	for command in ("metadata", "prepare", "upload-inputs"):
		options = commands.add_parser(command)
		options.add_argument("--tag", required=True)
		options.add_argument("--repository", required=True)
		options.add_argument("--github-output", type=Path)
		if command != "upload-inputs":
			options.add_argument("--metadata", type=Path, required=True)
		if command == "prepare":
			options.add_argument("--source-root", type=Path, required=True)
			options.add_argument("--package", type=Path, required=True)
			options.add_argument("--output-directory", type=Path, required=True)
			options.add_argument("--summary", type=Path)
		if command == "upload-inputs":
			options.add_argument("--directory", type=Path, required=True)
			options.add_argument("--sha256", required=True)
	check_package_command = commands.add_parser("check-package")
	check_package_command.add_argument("--tag", required=True)
	check_package_command.add_argument("--source-root", type=Path, required=True)
	check_package_command.add_argument("--package", type=Path, required=True)
	commands.add_parser("check-environment")


def main(argv: list[str] | None = None) -> int:
	parser = argparse.ArgumentParser(description=__doc__)
	_command_parsers(parser)
	args = parser.parse_args(argv)
	try:
		if args.command == "check-environment":
			require_reviewers(parse_json(sys.stdin.read()))
			print("Nexus environment has required reviewers.")
			return 0
		if args.command == "check-package":
			version: str = version_from_tag(args.tag)
			check_package(args.package, args.source_root.resolve(), version)
			print(f"Checked {args.package.name} for {version}.")
			return 0
		if args.command == "upload-inputs":
			result: dict[str, object] = upload_inputs(
				args.directory, args.tag, args.repository, args.sha256
			)
		else:
			metadata: object = parse_json(args.metadata.read_bytes())
			result = (
				inspect_release(metadata, args.tag, args.repository)
				if args.command == "metadata"
				else prepare_release(
					metadata,
					args.tag,
					args.repository,
					args.source_root.resolve(),
					args.package,
					args.output_directory,
				)
			)
		if args.github_output:
			write_outputs(args.github_output, result)
		if args.command == "prepare" and args.summary:
			args.summary.write_text(
				f"## Prepared Nexus upload\n\nSource: {result['release_url']}\n\n"
				f"ZIP: `{result['filename']}`\n\nSHA-256: `{result['sha256']}`\n\n"
				"Nothing has been uploaded by preparation. "
				"Review the release wording before approving.\n\n"
				f"### Upload wording\n\n{result['changelog']}\n",
				encoding="utf-8",
			)
		label: str = "Selected" if args.command == "metadata" else "Verified"
		print(f"{label} {result['filename']}: SHA-256 {result['sha256']}")
		return 0
	except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile) as error:
		print(f"Nexus preparation failed: {error}", file=sys.stderr)
		return 1


if __name__ == "__main__":
	sys.exit(main())
