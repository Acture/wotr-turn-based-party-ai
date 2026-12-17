"""Offline controls for preparing Nexus uploads; never contacts Nexus."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from prepare_nexus_release import (
	changelog_section,
	expected_zip_entries,
	inspect_release,
	parse_json,
	prepare_release,
	require_reviewers,
	upload_inputs,
	write_outputs,
)

ROOT: Path = Path(__file__).resolve().parents[1]
MOD: str = "TurnBasedPartyAI"


class NexusReleaseTests(unittest.TestCase):
	def setUp(self) -> None:
		self.temporary: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory(
			prefix="nexus-release-test-"
		)
		self.addCleanup(self.temporary.cleanup)
		self.directory: Path = Path(self.temporary.name)
		info: object = parse_json((ROOT / f"src/{MOD}/Info.json").read_bytes())
		if not isinstance(info, dict) or not isinstance(info.get("Version"), str):
			raise ValueError("Info.json Version is missing.")
		self.version: str = info["Version"]
		self.tag: str = "v" + self.version
		self.repository: str = "Acture/wotr-turn-based-party-ai"
		self.source: Path = self.directory / "source"
		for relative in (
			f"src/{MOD}/{MOD}.csproj",
			f"src/{MOD}/Info.json",
			"CHANGELOG.md",
		):
			target: Path = self.source / relative
			target.parent.mkdir(parents=True, exist_ok=True)
			shutil.copyfile(ROOT / relative, target)
		self.package: Path = self.directory / f"{MOD}-{self.version}.zip"
		self.info_entry: str = f"{MOD}/Info.json"
		self.dll_entry: str = f"{MOD}/{MOD}.dll"
		self.archive()
		self.output: Path = self.directory / "ready"

	def archive(
		self,
		omit: str | None = None,
		overrides: dict[str, bytes] | None = None,
		extra: dict[str, bytes] | None = None,
	) -> None:
		info: bytes = (self.source / f"src/{MOD}/Info.json").read_bytes()
		payload: dict[str, bytes] = {
			self.info_entry: (overrides or {}).get(self.info_entry, info),
			self.dll_entry: b"fixture, not a game or mod assembly",
		}
		with zipfile.ZipFile(self.package, "w") as archive:
			for name, data in payload.items():
				if name != omit:
					archive.writestr(name, data)
			for name, value in (extra or {}).items():
				archive.writestr(name, value)
		self.digest: str = hashlib.sha256(self.package.read_bytes()).hexdigest()
		self.metadata: dict[str, object] = {
			"tag_name": self.tag,
			"draft": False,
			"prerelease": True,
			"published_at": "2026-11-21T00:00:00Z",
			"html_url": f"https://github.com/{self.repository}/releases/tag/{self.tag}",
			"assets": [
				{
					"id": 123,
					"name": self.package.name,
					"state": "uploaded",
					"size": self.package.stat().st_size,
					"digest": "sha256:" + self.digest,
				}
			],
		}

	def prepare(self) -> dict[str, object]:
		return prepare_release(
			self.metadata, self.tag, self.repository, self.source, self.package, self.output
		)

	def test_packaging_target_defines_the_zip_entries(self) -> None:
		project: str = (ROOT / f"src/{MOD}/{MOD}.csproj").read_text(encoding="utf-8")
		self.assertEqual(
			expected_zip_entries(project, MOD),
			frozenset({self.info_entry, self.dll_entry}),
		)
		changed: str = project.replace(
			'SourceFiles="$(TargetPath);$(OutDir)Info.json"',
			'SourceFiles="$(TargetPath);$(OutDir)Info.json;$(OutDir)extra.txt"',
		)
		with self.assertRaisesRegex(ValueError, "PackageMod"):
			expected_zip_entries(changed, MOD)

	def test_published_prerelease_metadata_selects_exact_asset(self) -> None:
		result: dict[str, object] = inspect_release(self.metadata, self.tag, self.repository)
		self.assertEqual(result["version"], self.version)
		self.assertEqual(result["filename"], self.package.name)
		self.assertEqual(result["asset_id"], 123)
		self.assertEqual(result["sha256"], self.digest)

	def test_draft_unpublished_or_wrong_release_is_rejected(self) -> None:
		for field, value in (
			("draft", True),
			("draft", "false"),
			("published_at", None),
			("published_at", True),
			("tag_name", "v99.0.0"),
			("html_url", "https://example.com/release"),
		):
			with self.subTest(field=field, value=value):
				metadata: dict[str, object] = copy.deepcopy(self.metadata)
				metadata[field] = value
				with self.assertRaisesRegex(ValueError, "release|published|draft"):
					inspect_release(metadata, self.tag, self.repository)

	def test_missing_duplicate_or_unfinished_zip_is_rejected(self) -> None:
		assets: object = self.metadata["assets"]
		assert isinstance(assets, list)
		for replacement in (
			[],
			assets * 2,
			[{**assets[0], "state": "new"}],
			[{**assets[0], "name": "wrong.zip"}],
		):
			with self.subTest(assets=replacement):
				metadata: dict[str, object] = {**self.metadata, "assets": replacement}
				with self.assertRaisesRegex(ValueError, "asset|ZIP"):
					inspect_release(metadata, self.tag, self.repository)

	def test_digest_size_and_asset_id_must_be_unambiguous(self) -> None:
		for field, value in (
			("digest", None),
			("digest", "sha256:no"),
			("digest", "md5:" + self.digest),
			("size", 0),
			("size", True),
			("id", 0),
			("id", "123"),
		):
			with self.subTest(field=field, value=value):
				metadata: dict[str, object] = copy.deepcopy(self.metadata)
				assets: object = metadata["assets"]
				assert isinstance(assets, list)
				assets[0][field] = value
				with self.assertRaises(ValueError):
					inspect_release(metadata, self.tag, self.repository)

	def test_tag_and_repository_cannot_inject_paths_or_runner_commands(self) -> None:
		for tag in ("../v0.2.1", "v0.2.1\nother=1", "v0.2.1-rc1", "--help", "v0.2"):
			with self.subTest(tag=tag), self.assertRaises(ValueError):
				inspect_release(self.metadata, tag, self.repository)
		for repository in (
			"../outside",
			"Acture/wotr-turn-based-party-ai\nother=1",
			"https://github.com/Acture/wotr-turn-based-party-ai",
		):
			with self.subTest(repository=repository), self.assertRaises(ValueError):
				inspect_release(self.metadata, self.tag, repository)

	def test_preparation_keeps_exact_zip_and_version_changelog(self) -> None:
		result: dict[str, object] = self.prepare()
		self.assertEqual((self.output / self.package.name).read_bytes(), self.package.read_bytes())
		self.assertEqual(result["sha256"], self.digest)
		wording: object = result["changelog"]
		self.assertIsInstance(wording, str)
		assert isinstance(wording, str)
		self.assertTrue(wording.startswith(f"## {self.version} "))
		self.assertIn("The game's AI plays", wording)
		self.assertNotIn("Simplified Chinese", wording)
		self.assertNotIn("publish an existing release ZIP", wording)
		manifest: object = json.loads(
			(self.output / "nexus-upload.json").read_text(encoding="utf-8")
		)
		self.assertEqual(manifest, result)
		inputs: dict[str, object] = upload_inputs(
			self.output, self.tag, self.repository, self.digest
		)
		self.assertEqual(inputs["sha256"], self.digest)
		self.assertEqual(
			Path(str(inputs["package_path"])), (self.output / self.package.name).resolve()
		)

	def test_corrupt_download_and_wrong_size_fail_before_output(self) -> None:
		self.package.write_bytes(self.package.read_bytes() + b"changed")
		with self.assertRaisesRegex(ValueError, "size|SHA-256"):
			self.prepare()
		self.assertFalse(self.output.exists())

	def test_package_and_source_failures_are_not_bypassed(self) -> None:
		cases: tuple[tuple[str | None, dict[str, bytes] | None, dict[str, bytes] | None], ...] = (
			(self.info_entry, None, None),
			(None, {self.info_entry: b"wrong"}, None),
			(None, None, {"Game.dll": b"must not publish"}),
			(None, None, {"nested/TurnBasedPartyAI.dll": b"must not publish"}),
			(None, None, {"scripts/tool.py": b"must not publish"}),
			(None, None, {"../outside": b"must not publish"}),
			(None, None, {f"{MOD}/{MOD}.pdb": b"junk"}),
			(None, None, {"Wrath_Data/Managed/Assembly-CSharp.dll": b"game"}),
			(None, None, {"saves/Manual_1.zks": b"save"}),
			(None, None, {"Localization/en.json": b"{}"}),
			(None, None, {f"{MOD}/bin/junk.txt": b"junk"}),
			(None, None, {"content/ui.bundle": b"bundle"}),
		)
		for omit, overrides, extra in cases:
			with self.subTest(omit=omit, extra=None if extra is None else sorted(extra)):
				self.archive(omit=omit, overrides=overrides, extra=extra)
				with self.assertRaises(ValueError):
					self.prepare()
				self.assertFalse(self.output.exists())

	def test_matching_tag_source_is_used_not_workflow_worktree(self) -> None:
		path: Path = self.source / f"src/{MOD}/Info.json"
		path.write_bytes(path.read_bytes() + b"\n")
		with self.assertRaisesRegex(ValueError, "Info.json"):
			self.prepare()
		self.assertFalse(self.output.exists())

	def test_info_version_must_match_the_release_tag(self) -> None:
		path: Path = self.source / f"src/{MOD}/Info.json"
		parsed: object = json.loads(path.read_text(encoding="utf-8"))
		assert isinstance(parsed, dict)
		parsed["Version"] = "9.9.9"
		path.write_bytes(json.dumps(parsed).encode())
		self.archive()
		with self.assertRaisesRegex(ValueError, "version"):
			self.prepare()
		self.assertFalse(self.output.exists())

	def test_project_version_must_match_the_release_tag(self) -> None:
		path: Path = self.source / f"src/{MOD}/{MOD}.csproj"
		text: str = path.read_text(encoding="utf-8").replace(
			f"<Version>{self.version}</Version>", "<Version>9.9.9</Version>", 1
		)
		path.write_text(text, encoding="utf-8")
		with self.assertRaisesRegex(ValueError, "project Version"):
			self.prepare()
		self.assertFalse(self.output.exists())

	def test_mismatched_release_and_source_version_is_rejected(self) -> None:
		self.metadata["tag_name"] = "v99.0.0"
		self.metadata["html_url"] = f"https://github.com/{self.repository}/releases/tag/v99.0.0"
		assets: object = self.metadata["assets"]
		assert isinstance(assets, list)
		assets[0]["name"] = f"{MOD}-99.0.0.zip"
		with self.assertRaises(ValueError):
			prepare_release(
				self.metadata, "v99.0.0", self.repository, self.source, self.package, self.output
			)
		self.assertFalse(self.output.exists())

	def test_changelog_extracts_only_the_exact_nonempty_version(self) -> None:
		path: Path = self.directory / "changelog.md"
		path.write_text(
			f"# Changelog\n## {self.version}0 date\n\nwrong\n\n"
			f"## {self.version} date\n\nreviewed text\n\n## 0.0.0 date\n\nolder\n",
			encoding="utf-8",
		)
		section: str = changelog_section(path, self.version)
		self.assertIn("reviewed text", section)
		self.assertNotIn("wrong", section)
		self.assertNotIn("older", section)
		path.write_text(f"## {self.version} date\n\n## 0.0.0 date\n\nolder\n", encoding="utf-8")
		with self.assertRaisesRegex(ValueError, "nonempty changelog"):
			changelog_section(path, self.version)

	def test_upload_stage_rechecks_bytes_and_prepared_checksum(self) -> None:
		self.prepare()
		with self.assertRaisesRegex(ValueError, "SHA-256"):
			upload_inputs(self.output, self.tag, self.repository, "0" * 64)
		package: Path = self.output / self.package.name
		package.write_bytes(package.read_bytes() + b"changed")
		with self.assertRaisesRegex(ValueError, "size|SHA-256"):
			upload_inputs(self.output, self.tag, self.repository, self.digest)

	def test_upload_manifest_cannot_choose_arbitrary_file(self) -> None:
		self.prepare()
		path: Path = self.output / "nexus-upload.json"
		manifest: object = json.loads(path.read_text(encoding="utf-8"))
		assert isinstance(manifest, dict)
		manifest["filename"] = "../outside.zip"
		path.write_text(json.dumps(manifest), encoding="utf-8")
		with self.assertRaisesRegex(ValueError, "filename|ZIP"):
			upload_inputs(self.output, self.tag, self.repository, self.digest)

	def test_missing_required_reviewer_protection_fails_closed(self) -> None:
		for environment in (
			[],
			{},
			{"protection_rules": None},
			{"protection_rules": [None]},
			{"protection_rules": []},
			{"protection_rules": [{"type": "wait_timer"}]},
			{"protection_rules": [{"type": "required_reviewers", "reviewers": []}]},
		):
			with (
				self.subTest(environment=environment),
				self.assertRaisesRegex(ValueError, "reviewer"),
			):
				require_reviewers(environment)
		require_reviewers(
			{
				"protection_rules": [
					{
						"type": "required_reviewers",
						"reviewers": [{"type": "User", "reviewer": {"id": 1}}],
					}
				]
			}
		)

	def test_multiline_runner_outputs_preserve_text_without_injection(self) -> None:
		path: Path = self.directory / "outputs"
		value: str = "first\nname=not_an_output\nlast"
		write_outputs(path, {"changelog": value, "version": self.version})
		lines: list[str] = path.read_text(encoding="utf-8").splitlines()
		name, delimiter = lines[0].split("<<", 1)
		self.assertEqual(name, "changelog")
		end: int = lines.index(delimiter, 1)
		self.assertEqual("\n".join(lines[1:end]), value)
		self.assertEqual(lines[end + 1], f"version={self.version}")

	def test_malformed_metadata_shapes_have_explicit_cli_errors(self) -> None:
		path: Path = self.directory / "metadata.json"
		for data in ([], {**self.metadata, "assets": [None]}, {**self.metadata, "assets": None}):
			with self.subTest(data=data):
				path.write_text(json.dumps(data), encoding="utf-8")
				result: subprocess.CompletedProcess[str] = subprocess.run(
					[
						sys.executable,
						str(ROOT / "scripts/prepare_nexus_release.py"),
						"metadata",
						"--metadata",
						str(path),
						"--tag",
						self.tag,
						"--repository",
						self.repository,
					],
					capture_output=True,
					text=True,
					check=False,
				)
				self.assertNotEqual(result.returncode, 0)
				self.assertEqual(result.stdout, "")
				self.assertIn("Nexus preparation failed:", result.stderr)
				self.assertNotIn("Traceback", result.stderr)

	def test_cli_preparation_writes_summary_and_safe_upload_outputs(self) -> None:
		path: Path = self.directory / "metadata.json"
		path.write_text(json.dumps(self.metadata), encoding="utf-8")
		summary: Path = self.directory / "summary.md"
		outputs: Path = self.directory / "outputs"
		result: subprocess.CompletedProcess[str] = subprocess.run(
			[
				sys.executable,
				str(ROOT / "scripts/prepare_nexus_release.py"),
				"prepare",
				"--metadata",
				str(path),
				"--tag",
				self.tag,
				"--repository",
				self.repository,
				"--source-root",
				str(self.source),
				"--package",
				str(self.package),
				"--output-directory",
				str(self.output),
				"--summary",
				str(summary),
				"--github-output",
				str(outputs),
			],
			capture_output=True,
			text=True,
			check=False,
		)
		self.assertEqual(result.returncode, 0, result.stderr)
		text: str = summary.read_text(encoding="utf-8")
		self.assertIn(self.digest, text)
		self.assertIn("Upload wording", text)
		self.assertIn("changelog<<", outputs.read_text(encoding="utf-8"))
		self.assertEqual((self.output / self.package.name).read_bytes(), self.package.read_bytes())

	def test_check_package_cli_gates_the_zip_without_a_published_release(self) -> None:
		command: list[str] = [
			sys.executable,
			str(ROOT / "scripts/prepare_nexus_release.py"),
			"check-package",
			"--tag",
			self.tag,
			"--source-root",
			str(self.source),
			"--package",
			str(self.package),
		]
		accepted: subprocess.CompletedProcess[str] = subprocess.run(
			command, capture_output=True, text=True, check=False
		)
		self.assertEqual(accepted.returncode, 0, accepted.stderr)
		self.assertIn(f"Checked {self.package.name} for {self.version}.", accepted.stdout)
		mismatched: list[str] = command.copy()
		mismatched[command.index("--tag") + 1] = "v9.9.9"
		rejected: subprocess.CompletedProcess[str] = subprocess.run(
			mismatched, capture_output=True, text=True, check=False
		)
		self.assertNotEqual(rejected.returncode, 0)
		self.assertEqual(rejected.stdout, "")
		self.assertIn("Nexus preparation failed:", rejected.stderr)
		self.assertIn("does not match", rejected.stderr)
		self.assertNotIn("Traceback", rejected.stderr)


if __name__ == "__main__":
	unittest.main()
