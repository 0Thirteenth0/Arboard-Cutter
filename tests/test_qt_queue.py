"""The Qt queue must stay editable even with delayed or invalid background results."""
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pymupdf as fitz
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest

from src.artboard_cutter_core.jobs import load_job, save_job
from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_ui.backend import SAMPLE_PATH, load_document
from tests.qt_case import DesktopCase


class QueueTests(DesktopCase):
    def test_rename_keeps_invalid_input_available_for_correction(self):
        key, = self.queue()
        with patch("src.artboard_cutter_ui.library.QInputDialog.getText",
                   side_effect=[("Wall?", True), ("West wall", True)]) as prompt:
            self.w.rename(key)
        self.assertEqual(prompt.call_args.kwargs["text"], "Wall?")
        self.assertEqual(self.messages[0][0], "Invalid output name")
        self.assertEqual(self.w.profile.file_name, "West wall")
        self.assertEqual(self.w.tree.items[key].text(0), "West wall")
        self.assertIn(key, self.w.tree.checked)

    @patch("sys.frozen", True, create=True)
    def test_frozen_sample_is_a_durable_source_for_jobs_and_recovery(self):
        w = self.w
        w.sample_button.click()
        self.wait()
        path = Path(w.profile.file_path)
        self.assertNotEqual(path, SAMPLE_PATH)
        # Windows may give TEMP an 8.3 alias while the importer resolves long paths.
        self.assertTrue(path.resolve(strict=True).is_relative_to((self.root / "state").resolve(strict=True)))
        self.assertEqual(path.read_bytes(), SAMPLE_PATH.read_bytes())
        self.assertEqual(w.profile.panel_widths, "1000 1000 1000")
        self.assertTrue(w.profile.overlap_marks)
        job = self.root / "Demo.artboard-job"
        w.save_job_path(job)
        self.wait()
        w.save_recovery()
        w.session.writer.flush()
        for saved in (job, w.session.path):
            self.assertEqual(Path(load_job(saved)[0].file_path), path)
        w.replace_queue([])
        path.write_bytes(b"operator changes")
        w.sample_button.click()
        self.wait()
        self.assertEqual(path.read_bytes(), b"operator changes")
        self.assertEqual(self.messages[-1][0], "Could not open sample")
        self.assertFalse(w.profiles)

    def test_checking_updates_footer_without_switching_rows(self):
        w = self.w
        self.queue()
        w.drawer.none_button.click()
        self.assertFalse(w.run.isEnabled())
        self.assertIn("Select artboards", w.status.toolTip())
        w.drawer.all_button.click()
        self.assertTrue(w.run.isEnabled())
        self.assertNotIn("Select artboards", w.status.toolTip())

    def multipage(self):
        path = self.root / "Grouped.ai"
        with fitz.open() as doc:
            for index in range(4):
                doc.new_page(width=90 + index, height=100).insert_text((4, 15), str(index))
            doc.save(path)
        return create_artwork_profiles(path)

    def test_four_page_selection_exports_all_pages_and_restores_the_saved_subset(self):
        w, c = self.w, self.w.canvas
        pages = self.multipage()
        for p in pages:
            p.export_mode = "PDF Preserve"
            p.apply_export_mode_rules()
        keys = self.queue(*pages)
        group = w.tree.topLevelItem(0)
        group.setExpanded(False)
        self.assertIn("0/4", w.drawer.queue_tab.text())
        self.assertFalse(w.run.isEnabled())
        c.setFocus()
        QTest.keyClick(c, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(group.checkState(0), Qt.CheckState.Checked)
        self.assertIn("4/4", w.drawer.queue_tab.text())
        self.assertEqual(c.selected_boards, set(keys))
        self.assertTrue(w.run.isEnabled())
        w.run.click()
        self.wait()
        self.assertEqual({p.name for p in self.out.iterdir()}, {f"Grouped{i}_1.pdf" for i in range(1, 5)})
        for i in range(4):
            with fitz.open(self.out / f"Grouped{i+1}_1.pdf") as pdf:
                self.assertEqual(pdf[0].get_text().strip(), str(i))
        w.tree.check(keys[::2], False)
        self.assertEqual(c.selected_boards, set(keys[1::2]))
        job = self.root / "subset.artboard-job"
        w.save_job_path(job)
        self.wait()
        restored = self.queue(*load_job(job))
        self.assertEqual(c.selected_boards, set(restored[1::2]))
        self.assertEqual(c.selected_boards, w.tree.checked)
        self.assertIn("2/4", w.drawer.queue_tab.text())
        self.assertFalse(w.inspector.isVisible())

    def test_multifile_drop_group_and_checked_rows(self):
        rows = self.multipage()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in (str(self.source), rows[0].file_path, str(self.source))])
        args = Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        w = self.w
        enter = QDragEnterEvent(QPointF(10, 10), *args)
        self.app.sendEvent(w, enter)
        self.assertTrue(enter.isAccepted())
        self.app.sendEvent(w, QDropEvent(QPointF(10, 10), *args))
        self.wait()
        self.assertEqual(len(w.profiles), 5)
        self.assertFalse(w.tree.checked)
        self.assertTrue(w.canvas.isVisible())
        self.assertFalse(w.tree.isVisible())
        self.assertEqual(len(w.canvas.scene.rects), 5)
        w.drawer.queue_tab.click()
        self.assertTrue(w.tree.isVisible())
        group = w.tree.topLevelItem(1)
        self.assertEqual(group.childCount(), 4)
        w.tree.setCurrentItem(group)
        QTest.keyClick(w.tree, Qt.Key_Space)
        self.assertEqual(len(w.tree.checked), 4)
        self.assertEqual(group.text(3), "4/4 selected")
        self.assertTrue(w.run.isEnabled())
        w.tree.setCurrentItem(group.child(1))
        QTest.keyClick(w.tree, Qt.Key_Space)
        self.assertEqual(w.profile.source_page_index, 1)
        self.assertEqual(group.checkState(0), Qt.CheckState.PartiallyChecked)
        w.remove_selected()
        self.assertEqual(len(w.profiles), 4)
        self.assertEqual(group.text(3), "3/3 selected")
        w.tree.setCurrentItem(group)
        w.remove_selected()
        self.wait()
        self.assertEqual(len(w.profiles), 1)
        self.assertTrue(self.source.samefile(w.profile.file_path))
        self.assertFalse(w.tree.checked)

    def test_latest_selected_artwork_wins_when_first_preview_is_slow(self):
        w = self.w
        source = self.png("Other")
        waiting, release = Event(), Event()

        def render(path, *args, **kwargs):
            if path == self.source:
                waiting.set()
                release.wait(5)
            return load_document(path, *args, **kwargs)

        with patch("src.artboard_cutter_ui.library.load_document", side_effect=render):
            w.replace_queue([self.row(), self.row(source)])
            self.wait(waiting.is_set)
            other = list(w.profiles)[1]
            w.tree.select_key(other)
            w.height_edit.setText("87")
            self.assertTrue(w.canvas.image.isNull())
            release.set()
            self.wait()
        self.assertEqual(w.active, other)
        self.assertEqual(w.profile.height_mm, "87")
        self.assertFalse(w.canvas.image.isNull())
        self.assertEqual(w.canvas.options.height_mm, 87)
        w.clear()
        self.assertTrue(w.canvas.image.isNull())
        self.assertFalse(w.canvas.options)
        self.assertFalse(w.run.isEnabled())

    def test_clear_then_readd_same_source_discards_previous_import(self):
        w = self.w
        entered, release = Event(), Event()

        def delayed(path, **kwargs):
            if not entered.is_set():
                entered.set()
                release.wait(5)
                raise RuntimeError("Stale import")
            return create_artwork_profiles(path, **kwargs)

        with patch("src.artboard_cutter_ui.library.create_artwork_profiles", side_effect=delayed):
            w.add_files([self.source])
            self.wait(entered.is_set)
            w.clear()
            w.add_files([self.source])
            release.set()
            self.wait()
        self.assertEqual(len(w.profiles), 1)
        self.assertEqual(w.profile.output_status, "Ready")
        self.assertNotIn("Stale import", w.drawer.log.toPlainText())

    def test_remove_while_names_pending_keeps_indices_and_manual_edits(self):
        w = self.w
        keys = self.queue(*self.multipage())
        gate = Event()

        def names(*args, **kwargs):
            gate.wait(5)
            return ["First", "Second", "Manual", "W:all"]

        with patch("src.artboard_cutter_ui.library.get_illustrator_artboard_names", side_effect=names) as lookup:
            w.fetch_names()
            w.tree.select_key(keys[1])
            w.remove_selected()
            w.tree.rename(keys[0], "Manual")
            gate.set()
            self.wait()
        self.assertTrue(lookup.call_args.kwargs["require_running"])
        self.assertEqual([p.file_name for p in w.profiles.values()], ["Manual", "Manual2", "W_all"])

    def test_name_result_cannot_change_frozen_export_or_a_newer_request(self):
        w = self.w
        keys = self.queue(*self.multipage())
        first = Event()
        with patch("src.artboard_cutter_ui.library.get_illustrator_artboard_names",
                   side_effect=lambda *a, **kw: first.wait(5) and ["Old"] * 4):
            w.fetch_names()
            self.wait(lambda: bool(w.names_pending))
            with patch("src.artboard_cutter_ui.library.get_illustrator_artboard_names", return_value=["Fresh"] * 4):
                w.fetch_names()
                self.wait(lambda: not w.names_pending)
            first.set()
            self.wait()
        self.assertTrue(all(p.file_name.startswith("Fresh") for p in w.profiles.values()))
        w.tree.check(keys[:1], True)
        with patch("src.artboard_cutter_ui.library.get_illustrator_artboard_names", return_value=["Changed"] * 4):
            w.fetch_names()
            w.export()
            self.wait()
        self.assertEqual(w.profiles[keys[0]].output_status, "Done")
        self.assertTrue((self.out / "Fresh_1.pdf").is_file())

    def test_load_checks_invalid_and_declined_jobs_before_changing_rows(self):
        w = self.w
        self.queue()
        path = self.root / "Job.artboard-job"
        path.write_text('{"version": 2, "profiles": [{"file_path": "test", "export_mode": "invalid"}]}')
        w.load_job_path(path)
        self.wait()
        self.assertEqual(w.profile.file_path, str(self.source))
        self.assertEqual(self.messages[-1][0], "Could not load job")
        other = self.png("Other")
        save_job(path, [self.row(other)])
        w.confirm = lambda title, text: False
        w.load_job_path(path)
        self.wait()
        self.assertEqual(w.profile.file_path, str(self.source))
        self.assertFalse(w.busy)

    def test_save_waits_for_import_and_rejects_reserved_snapshot(self):
        w = self.w
        self.queue()
        path = self.root / "New job.artboard-job"
        w.add_files([self.png("Another")])
        with patch("src.artboard_cutter_ui.session.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            w.save_job_dialog()
            self.wait()
        self.assertEqual(len(load_job(path)), 2)
        w.save_job_path(w.session.path)
        self.assertIn("reserved", self.messages[-1][1])

    def test_normal_job_keeps_output_folder_and_pending_count(self):
        w = self.w
        path = self.root / "Queue.artboard-job"
        row = self.row(pending_panel_count="7")
        save_job(path, [row], recovery_output_dir=str(self.root / "wrong"))
        w.startup(path)
        self.wait()
        self.assertEqual(w.directory, self.out)
        self.assertEqual(w.count.text(), "7")
        w.export()
        self.assertIn("unapplied", self.messages[-1][1])
        self.assertFalse(self.out.exists())
        w.count.setText("2")
        self.assertIsNone(w.profile.pending_panel_count)
        self.assertEqual(w.profile.panel_widths, "18 18")

    def test_retry_rejects_pending_count_before_changing_other_checked_rows(self):
        w = self.w
        rows = self.row(output_status="Done"), self.row(self.png("Other"), output_status="Error",
                                                      pending_panel_count="3", selected=False)
        self.queue(*rows)
        w.retry()
        self.assertEqual([p.selected for p in w.profiles.values()], [True, False])
        self.assertEqual(w.profile.output_status, "Error")
        self.assertFalse(self.out.exists())

    def test_page_navigation_retains_precise_different_settings_and_undo(self):
        w = self.w
        keys = self.queue(*self.multipage())
        w.count.setValue(3)
        layout = w.profile.panel_widths
        w.height_edit.setText("45.3847")
        w.next.click()
        self.assertEqual(w.active, keys[1])
        w.count.setValue(2)
        w.previous.click()
        self.wait()
        self.assertEqual(w.profile.panel_widths, layout)
        self.assertEqual(w.height_edit.text(), "45.385")
        self.assertEqual(w.profile.height_mm, "45.3847")
        w.undo.click()
        self.assertNotEqual(w.profile.height_mm, "45.3847")
        self.assertEqual(len(w.profiles[keys[1]].panel_widths.split()), 2)

    def test_profile_previews_survive_invalid_numbers_and_display_original_sizes(self):
        w = self.w
        self.queue(replace(self.row(), panel_widths="bad", height_mm=".", overlap_mm=""))
        self.assertFalse(w.run.isEnabled())
        self.assertEqual(w.widths.fields[0].text(), "bad")
        w.reset()
        self.assertTrue(w.run.isEnabled())
        self.assertEqual(float(w.profile.height_mm), w.profile.original_height_mm)
        self.assertEqual(float(w.profile.panel_widths), w.profile.original_width_mm)
        self.assertEqual(w.profile.overlap_mm, "")
