"""Offline controls for drafting a GitHub Release from a version tag.

The tests call no GitHub API and create no release.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from draft_release import ReleaseDraft, release_draft
from prepare_nexus_release import MOD, changelog_section

ROOT: Path = Path(__file__).resolve().parents[1]
SOURCES: tuple[str, ...] = (
	f"src/{MOD}/Info.json",
	f"src/{MOD}/{MOD}.csproj",
	"CHANGELOG.md",
	"docs/nexus-description.bbcode",
)


class DraftReleaseTests(unittest.TestCase):
	def setUp(self) -> None:
		self.temporary: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory(
			prefix="draft-release-test-"
		)
		self.addCleanup(self.temporary.cleanup)
		self.directory: Path = Path(self.temporary.name)
		self.source: Path = self.directory / "source"
		self.copy_sources()

	def copy_sources(self) -> None:
		for relative in SOURCES:
			target: Path = self.source / relative
			target.parent.mkdir(parents=True, exist_ok=True)
			shutil.copyfile(ROOT / relative, target)

	def rewrite(self, version: str, date: str = "2026-11-21") -> None:
		info: Path = self.source / f"src/{MOD}/Info.json"
		info.write_text(
			info.read_text(encoding="utf-8").replace(
				'"Version": "0.0.1"', f'"Version": "{version}"', 1
			),
			encoding="utf-8",
		)
		project: Path = self.source / f"src/{MOD}/{MOD}.csproj"
		project.write_text(
			project.read_text(encoding="utf-8").replace(
				"<Version>0.0.1</Version>", f"<Version>{version}</Version>", 1
			),
			encoding="utf-8",
		)
		changelog: Path = self.source / "CHANGELOG.md"
		changelog.write_text(
			changelog.read_text(encoding="utf-8").replace(
				"## 0.0.1 - 2026-11-21", f"## {version} - {date}", 1
			),
			encoding="utf-8",
		)
		nexus: Path = self.source / "docs/nexus-description.bbcode"
		nexus.write_text(
			nexus.read_text(encoding="utf-8")
			.replace("Version 0.0.1", f"Version {version}", 1)
			.replace(f"{MOD}-0.0.1.zip", f"{MOD}-{version}.zip", 1),
			encoding="utf-8",
		)

	def test_repository_tag_v0_0_1_is_an_early_preview(self) -> None:
		draft: ReleaseDraft = release_draft(ROOT, "v0.0.1")
		self.assertEqual(draft.version, "0.0.1")
		self.assertEqual(draft.title, "Turn-Based Party AI 0.0.1 (Early preview)")
		self.assertTrue(draft.prerelease)
		self.assertEqual(draft.notes, changelog_section(ROOT / "CHANGELOG.md", "0.0.1"))
		self.assertTrue(draft.notes.startswith("## 0.0.1 - 2026-11-21\n"))
		self.assertIn("The game's AI plays", draft.notes)
		self.assertNotIn("publish an existing release ZIP", draft.notes)
		self.assertNotIn("本版", draft.notes)

	def test_copied_version_sources_match_the_repository(self) -> None:
		self.assertEqual(release_draft(self.source, "v0.0.1"), release_draft(ROOT, "v0.0.1"))

	def test_version_before_1_stays_an_early_preview(self) -> None:
		self.rewrite("0.2.0")
		draft: ReleaseDraft = release_draft(self.source, "v0.2.0")
		self.assertTrue(draft.prerelease)
		self.assertEqual(draft.title, "Turn-Based Party AI 0.2.0 (Early preview)")
		self.assertTrue(draft.notes.startswith("## 0.2.0 - 2026-11-21\n"))

	def test_version_1_is_not_a_prerelease(self) -> None:
		self.rewrite("1.2.3")
		draft: ReleaseDraft = release_draft(self.source, "v1.2.3")
		self.assertFalse(draft.prerelease)
		self.assertEqual(draft.title, "Turn-Based Party AI 1.2.3")
		self.assertNotIn("Early preview", draft.title)
		self.assertTrue(draft.notes.startswith("## 1.2.3 - 2026-11-21\n"))

	def test_each_version_source_must_match_the_tag(self) -> None:
		cases: tuple[tuple[str, str, str, str], ...] = (
			("info", f"src/{MOD}/Info.json", '"Version": "0.0.1"', "Info.json"),
			("project", f"src/{MOD}/{MOD}.csproj", "<Version>0.0.1</Version>", "Project Version"),
			("changelog", "CHANGELOG.md", "## 0.0.1 - 2026-11-21", "changelog"),
			("nexus", "docs/nexus-description.bbcode", f"{MOD}-0.0.1.zip", "nexus-description"),
		)
		for name, relative, needle, message in cases:
			with self.subTest(source=name):
				self.copy_sources()
				path: Path = self.source / relative
				path.write_text(
					path.read_text(encoding="utf-8").replace(
						needle, needle.replace("0.0.1", "9.9.9"), 1
					),
					encoding="utf-8",
				)
				with self.assertRaisesRegex(ValueError, message):
					release_draft(self.source, "v0.0.1")

	def test_changelog_heading_must_use_an_iso_date(self) -> None:
		path: Path = self.source / "CHANGELOG.md"
		path.write_text(
			path.read_text(encoding="utf-8").replace(
				"## 0.0.1 - 2026-11-21", "## 0.0.1 someday", 1
			),
			encoding="utf-8",
		)
		with self.assertRaisesRegex(ValueError, "dated"):
			release_draft(self.source, "v0.0.1")

	def test_empty_changelog_section_is_rejected(self) -> None:
		(self.source / "CHANGELOG.md").write_text(
			"# Changelog\n\n## Unreleased\n\npending\n\n"
			"## 0.0.1 - 2026-11-21\n\n## 0.0.0 - 2020-01-01\n\nolder\n",
			encoding="utf-8",
		)
		with self.assertRaisesRegex(ValueError, "nonempty changelog"):
			release_draft(self.source, "v0.0.1")

	def test_display_name_must_be_one_line(self) -> None:
		path: Path = self.source / f"src/{MOD}/Info.json"
		parsed: object = json.loads(path.read_text(encoding="utf-8"))
		assert isinstance(parsed, dict)
		parsed["DisplayName"] = "Turn-Based Party AI\nprerelease=false"
		path.write_text(json.dumps(parsed), encoding="utf-8")
		with self.assertRaisesRegex(ValueError, "DisplayName"):
			release_draft(self.source, "v0.0.1")

	def test_bad_tags_are_rejected(self) -> None:
		for tag in ("v0.0.1-rc1", "v0.2", "latest", "v01.0.0", "v0.0.1\nprerelease=false"):
			with self.subTest(tag=tag), self.assertRaises(ValueError):
				release_draft(ROOT, tag)

	def test_cli_prints_title_prerelease_and_notes(self) -> None:
		notes: Path = self.directory / "notes.md"
		outputs: Path = self.directory / "github-output.txt"
		result: subprocess.CompletedProcess[str] = subprocess.run(
			[
				sys.executable,
				str(ROOT / "scripts/draft_release.py"),
				"--tag",
				"v0.0.1",
				"--notes-file",
				str(notes),
				"--github-output",
				str(outputs),
			],
			check=False,
			capture_output=True,
			text=True,
		)
		self.assertEqual(result.returncode, 0, result.stderr)
		self.assertIn("title: Turn-Based Party AI 0.0.1 (Early preview)", result.stdout)
		self.assertIn("prerelease: true", result.stdout)
		self.assertIn("## 0.0.1 - 2026-11-21", result.stdout)
		self.assertIn("The game's AI plays", result.stdout)
		self.assertNotIn("Traceback", result.stderr)
		draft_notes: str = release_draft(ROOT, "v0.0.1").notes
		self.assertEqual(notes.read_text(encoding="utf-8").rstrip("\n"), draft_notes)
		recorded: str = outputs.read_text(encoding="utf-8")
		self.assertIn("title=Turn-Based Party AI 0.0.1 (Early preview)\n", recorded)
		self.assertIn("prerelease=true\n", recorded)
		self.assertIn("version=0.0.1\n", recorded)

	def test_cli_rejects_a_bad_tag_without_a_traceback(self) -> None:
		notes: Path = self.directory / "missing-notes.md"
		result: subprocess.CompletedProcess[str] = subprocess.run(
			[
				sys.executable,
				str(ROOT / "scripts/draft_release.py"),
				"--tag",
				"v0.0.1-rc1",
				"--notes-file",
				str(notes),
			],
			check=False,
			capture_output=True,
			text=True,
		)
		self.assertEqual(result.returncode, 1)
		self.assertEqual(result.stdout, "")
		self.assertIn("Release draft check failed:", result.stderr)
		self.assertNotIn("Traceback", result.stderr)
		self.assertFalse(notes.exists())


if __name__ == "__main__":
	unittest.main()
