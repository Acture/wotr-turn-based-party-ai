"""Check a pushed version tag and print the draft GitHub Release, without calling GitHub."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from prepare_nexus_release import (
	MOD,
	changelog_section,
	mod_project,
	parse_json,
	project_property,
	version_from_tag,
	write_outputs,
)

NEXUS_DESCRIPTION: str = "docs/nexus-description.bbcode"
CHANGELOG: str = "CHANGELOG.md"


@dataclass(frozen=True)
class ReleaseDraft:
	"""Title, prerelease flag and English notes for one tag."""

	version: str
	title: str
	prerelease: bool
	notes: str


def release_draft(root: Path, tag: str) -> ReleaseDraft:
	"""Check this repository's version sources and return the draft fields.

	A version before 1.0.0 (its first component is 0) is a prerelease, and its title
	ends with " (Early preview)", matching the published 0.0.1 release. Notes are the
	English CHANGELOG.md section, including its dated heading.
	"""
	version: str = version_from_tag(tag)
	project_path: Path = mod_project(root)
	project: str = project_path.read_text(encoding="utf-8")
	project_version: str | None = project_property(project, "Version")
	if project_version != version:
		raise ValueError(f"Project Version {project_version!r} does not match tag {tag}.")
	parsed: object = parse_json((project_path.parent / "Info.json").read_text(encoding="utf-8-sig"))
	if not isinstance(parsed, dict) or parsed.get("Version") != version:
		raise ValueError(f"Info.json Version does not match tag {tag}.")
	display: object = parsed.get("DisplayName")
	if not isinstance(display, str) or "\n" in display or "\r" in display or not display.strip():
		raise ValueError("Info.json DisplayName must be one non-empty line.")
	section: str = changelog_section(root / CHANGELOG, version)
	heading: str = section.splitlines()[0]
	if re.fullmatch(rf"## {re.escape(version)} - \d{{4}}-\d{{2}}-\d{{2}}\s*", heading) is None:
		raise ValueError(f"CHANGELOG.md needs a dated '## {version} - YYYY-MM-DD' section.")
	nexus: str = (root / NEXUS_DESCRIPTION).read_text(encoding="utf-8")
	for needle in (f"Version {version}", f"{MOD}-{version}.zip"):
		if needle not in nexus:
			raise ValueError(f"{NEXUS_DESCRIPTION} does not name {needle!r}.")
	prerelease: bool = version.startswith("0.")
	name: str = display.strip()
	title: str = f"{name} {version} (Early preview)" if prerelease else f"{name} {version}"
	return ReleaseDraft(version=version, title=title, prerelease=prerelease, notes=section)


def main(argv: list[str] | None = None) -> int:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--tag", required=True)
	parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
	parser.add_argument("--notes-file", type=Path, required=True)
	parser.add_argument("--github-output", type=Path)
	args = parser.parse_args(argv)
	try:
		draft: ReleaseDraft = release_draft(args.source_root.resolve(), args.tag)
		text: str = draft.notes if draft.notes.endswith("\n") else draft.notes + "\n"
		args.notes_file.write_text(text, encoding="utf-8")
		if args.github_output:
			write_outputs(
				args.github_output,
				{
					"version": draft.version,
					"title": draft.title,
					"prerelease": str(draft.prerelease).lower(),
				},
			)
		print(f"title: {draft.title}")
		print(f"prerelease: {str(draft.prerelease).lower()}")
		print("notes:")
		print(draft.notes)
		return 0
	except (ValueError, KeyError, OSError, UnicodeError) as error:
		print(f"Release draft check failed: {error}", file=sys.stderr)
		return 1


if __name__ == "__main__":
	sys.exit(main())
