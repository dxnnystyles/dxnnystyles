from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET

from scripts.prepare_3d_contribution import (
    ASSET_NAME,
    calendar_start,
    expected_calendar_cells,
    prepare,
    publish,
    readme_alt,
    replace_readme_alt,
    validate_snapshot,
    validate_svg,
)

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "assets/3d/profile-night-view.svg"


class ThreeDRefreshTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.artifact = self.root / "artifact"
        self.repo = self.root / "repo"
        (self.repo / "assets/3d").mkdir(parents=True)
        shutil.copy2(SOURCE, self.repo / "assets/3d" / ASSET_NAME)
        shutil.copy2(ROOT / "README.md", self.repo / "README.md")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def generated_fixture(self, end: date = date(2026, 11, 4)) -> Path:
        root = ET.parse(SOURCE).getroot()
        cells = [n for n in root.iter() if n.tag.endswith("rect") and n.get("class", "").startswith("cont-top-")]
        for cell in cells[expected_calendar_cells(end):]:
            parent = next(p for p in root.iter() if cell in list(p))
            parent.remove(cell)
        for _ in range(expected_calendar_cells(end) - len(cells)):
            root.insert(2, ET.Element("{http://www.w3.org/2000/svg}rect", {"class": "cont-top-0"}))
        period = next(n for n in root.iter() if n.tag.endswith("text") and " / " in (n.text or ""))
        period.text = f"{calendar_start(end)} / {end}"
        fixture = self.root / "generated-fixture.svg"
        ET.ElementTree(root).write(fixture, encoding="utf-8", xml_declaration=True)
        return fixture

    def make_artifact(self, source: Path | None = None, end: date = date(2026, 11, 4)) -> None:
        prepare(source or self.generated_fixture(end), self.artifact, end)

    def test_prepares_integrity_checked_calendar_with_expected_week_alignment(self) -> None:
        self.make_artifact()
        start, end, raw = validate_snapshot(self.artifact)
        self.assertEqual((start, end), (date(2025, 11, 2), date(2026, 11, 4)))
        self.assertEqual({path.name for path in self.artifact.iterdir()}, {ASSET_NAME, "snapshot.json"})
        self.assertEqual(hashlib.sha256(raw).hexdigest(), json.loads((self.artifact / "snapshot.json").read_text())["sha256"])
        self.assertEqual(len([n for n in ET.fromstring(raw).iter() if n.tag.endswith("rect") and n.get("class", "").startswith("cont-top-")]), 368)

    def test_rejects_malformed_svg_and_missing_inactive_day_cell(self) -> None:
        malformed = self.root / "malformed.svg"
        malformed.write_text("<svg><broken>", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "invalid 3D contribution SVG"):
            validate_svg(malformed)

        root = ET.parse(self.generated_fixture()).getroot()
        period = next(n for n in root.iter() if n.tag.endswith("text") and " / " in (n.text or ""))
        period.text = "2025-11-03 / 2026-11-04"
        wrong_period = self.root / "wrong-period.svg"
        ET.ElementTree(root).write(wrong_period, encoding="utf-8", xml_declaration=True)
        with self.assertRaisesRegex(ValueError, "calendar range"):
            prepare(wrong_period, self.root / "wrong-period-output", date(2026, 11, 4))

    def test_sunday_and_weekday_calendar_boundaries(self) -> None:
        for end, start, count in (
            (date(2026, 12, 27), date(2025, 12, 28), 365),
            (date(2026, 12, 26), date(2025, 12, 21), 371),
            (date(2028, 2, 29), date(2027, 2, 28), 367),
        ):
            self.assertEqual(calendar_start(end), start)
            self.assertEqual(expected_calendar_cells(end), count)
            artifact = self.root / f"artifact-{end}"
            prepare(self.generated_fixture(end), artifact, end)
            self.assertEqual(validate_snapshot(artifact)[:2], (start, end))

    def test_rejects_corrupt_artifact_hash_or_unexpected_file(self) -> None:
        self.make_artifact()
        (self.artifact / "snapshot.json").write_text('{"bad": true}\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unexpected schema"):
            validate_snapshot(self.artifact)
        shutil.rmtree(self.artifact)
        self.make_artifact()
        (self.artifact / "extra.txt").write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "exactly"):
            validate_snapshot(self.artifact)

    def test_formats_accurate_utc_range_and_changes_only_target_image_alt(self) -> None:
        self.assertEqual(
            readme_alt(date(2025, 11, 2), date(2026, 11, 4)),
            "Neon Ember three-dimensional Night View of dxnnystyles public GitHub contributions from November 2, 2025 through November 4, 2026 UTC. Snapshot updated November 4, 2026 UTC; not real time.",
        )
        original = (ROOT / "README.md").read_text(encoding="utf-8")
        updated = replace_readme_alt(original, readme_alt(date(2025, 11, 2), date(2026, 11, 4)))
        self.assertEqual(updated.count("src=\"assets/3d/profile-night-view.svg\""), 1)
        normalize = lambda text: re.sub(r'(<img\s+src="assets/3d/profile-night-view\.svg"\s+width="640"\s+alt=")[^"]*(">)', r'\1\2', text)
        self.assertEqual(normalize(updated), normalize(original))

    def test_changed_asset_and_date_are_prepared_together_and_repeat_is_noop(self) -> None:
        raw = self.generated_fixture().read_bytes() + b"\n"
        changed = self.root / ASSET_NAME
        changed.write_bytes(raw)
        self.make_artifact(changed)
        self.assertTrue(publish(self.artifact, self.repo))
        published_asset = (self.repo / "assets/3d" / ASSET_NAME).read_bytes()
        published_readme = (self.repo / "README.md").read_text(encoding="utf-8")
        self.assertEqual(published_asset, raw)
        self.assertIn("November 2, 2025 through November 4, 2026 UTC", published_readme)
        self.assertFalse(publish(self.artifact, self.repo))
        self.assertEqual((self.repo / "assets/3d" / ASSET_NAME).read_bytes(), published_asset)
        self.assertEqual((self.repo / "README.md").read_text(encoding="utf-8"), published_readme)

    def test_invalid_artifact_leaves_existing_asset_and_readme_untouched(self) -> None:
        self.make_artifact()
        before_asset = (self.repo / "assets/3d" / ASSET_NAME).read_bytes()
        before_readme = (self.repo / "README.md").read_bytes()
        (self.artifact / ASSET_NAME).write_text("<svg>", encoding="utf-8")
        with self.assertRaises(ValueError):
            publish(self.artifact, self.repo)
        self.assertEqual((self.repo / "assets/3d" / ASSET_NAME).read_bytes(), before_asset)
        self.assertEqual((self.repo / "README.md").read_bytes(), before_readme)

    def test_workflow_is_daily_manual_read_only_generation_and_separate_publication(self) -> None:
        workflow = (ROOT / ".github/workflows/update-3d-contributions.yml").read_text(encoding="utf-8")
        generate, publish_job = workflow.split("  publish:", 1)
        self.assertIn("cron: '45 6 * * *'", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("cancel-in-progress: false", workflow)
        self.assertIn("permissions: {}", workflow)
        self.assertIn("contents: read", generate)
        self.assertNotIn("contents: write", generate)
        self.assertIn("contents: write", publish_job)
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", generate)
        self.assertNotIn("GITHUB_TOKEN:", publish_job.split("      - name: Push the prepared 3D graph update", 1)[0])
        self.assertIn("yoshi389111/github-profile-3d-contrib@e235d118909be71eb7edb05482a3de4e76156df3", generate)
        self.assertIn("actions/upload-artifact@b7c566a772e6b6bfb58ed0dc250532a479d7789f", generate)
        self.assertIn("actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333", publish_job)
        self.assertIn("digest-mismatch: error", publish_job)
        self.assertIn("git add -- README.md assets/3d/profile-night-view.svg", publish_job)
        self.assertIn("git push", publish_job)


if __name__ == "__main__":
    unittest.main()
