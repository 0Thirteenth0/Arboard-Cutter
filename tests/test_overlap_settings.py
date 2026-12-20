"""Persistence and compatibility of optional overlap marks."""

import json
import tempfile
import unittest
from pathlib import Path

from src.artboard_cutter_core.jobs import load_job, load_recovery_job, save_job
from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_core.settings import AppSettings, load_settings, save_settings
from tests.helpers import make_multipage_pdf


class OverlapSettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.job = self.root / "panels.artboard-job"
        self.settings = self.root / "settings.json"

    def test_marks_are_opt_in_per_artwork_and_survive_job_and_recovery(self):
        source = self.root / "panels.pdf"
        make_multipage_pdf(source)
        self.assertTrue(all(p.overlap_marks is False for p in create_artwork_profiles(source)))
        profiles = create_artwork_profiles(source, overlap_marks=True, overlap_mark_opacity="42")
        self.assertTrue(all(p.overlap_marks is True for p in profiles))
        self.assertTrue(all(p.overlap_mark_opacity == "42" for p in profiles))
        profiles[1].overlap_marks = False
        profiles[1].overlap_mark_opacity = "12"
        save_job(self.job, profiles, recovery_output_dir=str(self.root))
        self.assertEqual(load_job(self.job), profiles)
        self.assertEqual(load_recovery_job(self.job), (profiles, str(self.root)))

    def test_existing_jobs_and_settings_default_to_unmarked(self):
        payload = {"version": 1, "profiles": [{"file_path": "panels.pdf", "overlap_mm": "20"}]}
        self.job.write_text(json.dumps(payload), encoding="utf-8")
        self.assertEqual(load_job(self.job)[0].overlap_mark_opacity, "20")
        self.settings.write_text('{"overlap_mm":"20","presets":{"Wall":{"overlap_mm":"20"}}}', encoding="utf-8")
        self.assertIs(load_job(self.job)[0].overlap_marks, False)
        settings = load_settings(self.settings)
        self.assertIs(settings.overlap_marks, False)
        self.assertEqual(settings.presets["Wall"], {"overlap_mm": "20"})

    def test_jobs_reject_non_boolean_mark_flags(self):
        for value in ("false", "True", 1, 0, None, []):
            with self.subTest(value=value):
                profile = {"file_path": "panels.pdf", "overlap_marks": value}
                self.job.write_text(json.dumps({"version": 1, "profiles": [profile]}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "overlap_marks must be true or false"):
                    load_job(self.job)

    def test_marked_jobs_require_a_reader_that_understands_marks(self):
        # Version 1 readers ignore unknown profile fields. They would silently
        # omit the marks from the export and discard the opacity on resave.
        source = self.root / "panels.pdf"
        make_multipage_pdf(source)
        profiles = create_artwork_profiles(source)
        save_job(self.job, profiles)
        self.assertEqual(json.loads(self.job.read_text(encoding="utf-8"))["version"], 1)
        profiles[-1].overlap_marks = True
        profiles[-1].overlap_mark_opacity = "36"
        save_job(self.job, profiles)
        payload = json.loads(self.job.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 2)
        self.assertEqual(load_job(self.job), profiles)
        # Early development jobs already had a switch and no opacity field.
        payload["version"] = 1
        del payload["profiles"][-1]["overlap_mark_opacity"]
        self.job.write_text(json.dumps(payload), encoding="utf-8")
        loaded = load_job(self.job)[-1]
        self.assertTrue(loaded.overlap_marks)
        self.assertEqual(loaded.overlap_mark_opacity, "20")

    def test_settings_use_a_boolean_and_presets_use_normalized_text(self):
        presets = {"Wall": {"overlap_marks": "True", "overlap_mark_opacity": "7"}, "Proof": {"overlap_marks": "False"}}
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                save_settings(AppSettings(overlap_marks=enabled, overlap_mark_opacity="29", presets=presets), self.settings)
                settings = load_settings(self.settings)
                self.assertIs(settings.overlap_marks, enabled)
                self.assertEqual(settings.overlap_mark_opacity, "29")
                self.assertEqual(settings.presets, presets)

    def test_malformed_settings_cannot_enable_marks(self):
        for value in ("True", "false", 1, ["yes"]):
            with self.subTest(value=value):
                payload = {
                    "overlap_marks": value,
                    "presets": {"Wall": {"overlap_marks": "bad"}, "Proof": {"overlap_marks": True}},
                }
                self.settings.write_text(json.dumps(payload), encoding="utf-8")
                settings = load_settings(self.settings)
                self.assertIs(settings.overlap_marks, False)
                self.assertEqual(settings.presets["Wall"]["overlap_marks"], "False")
                self.assertEqual(settings.presets["Proof"]["overlap_marks"], "True")
