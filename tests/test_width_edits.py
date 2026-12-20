"""A compact width label must always refer to the correct measurement."""

import json
import time
from unittest.mock import patch

from PIL import Image

from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.jobs import load_job, save_job
from src.artboard_cutter_core.profiles import create_artwork_profiles
from tests.helpers import make_grid_pdf
from tests.test_queue_safety import QueueWindowTestCase


class WidthEditTests(QueueWindowTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("src.artboard_cutter_core.export.get_logger"))
        self.app = self.window()
        self.insert(self.app, "panel")
        self.app.on_tree_select()
        self.entry = self.app.widths_entry
        self.profile = self.app._profiles[self.app._active_iid]
        self.original = "25.44224 25.44242 30"
        self.app._show_panel_widths(self.original)

    def test_delete_first_matching_label_preserves_the_second_in_job_and_tiff(self):
        self.assertEqual(self.entry.get(), "25.442 25.442 30")
        self.entry.delete(0, 7)
        path = self.root / "edited.artboard-job"
        save_job(path, [self.profile])
        [loaded] = load_job(path)
        self.assertEqual(loaded.panel_widths, "25.44242 30")
        widths = self.app._validate_profile_for_export(loaded).widths_mm
        opts = ExportOptions(0, widths, 20, 0, 300, self.root / "panels", export_fmt="tif")
        panel, _ = process_file(self.source, opts).output_paths
        with Image.open(panel) as im:
            self.assertEqual(im.size, (301, 236))

    def test_delete_any_one_of_three_matching_labels(self):
        for start, end, expected in (
            (0, 7, "25.44242 25.44212"),
            (7, 14, "25.44224 25.44212"),
            (13, 20, "25.44224 25.44242"),
        ):
            with self.subTest(start=start):
                self.app._show_panel_widths("25.44224 25.44242 25.44212")
                self.entry.delete(start, end)
                self.assertEqual(self.profile.panel_widths, expected)

    def test_separator_replacement_does_not_drop_precision_even_during_invalid_input(self):
        self.entry.delete(6, 7)
        self.assertEqual(self.profile.panel_widths, "25.44225.442 30")
        self.entry.insert(6, ", ")
        self.assertEqual(self.profile.panel_widths, "25.44224, 25.44242 30")
        self.entry.insert(2, "1")
        self.assertEqual(self.profile.panel_widths, "251.442, 25.44242 30")

    def test_paste_back_of_a_whole_equal_split_retains_total(self):
        self.app.widths_var.set("5000")
        self.app.panel_count_var.set("303")
        self.app.on_set_panel_count()
        shown = self.entry.get()
        self.entry.delete(0, "end")
        self.entry.insert(0, shown)
        widths = self.app._validate_profile_for_export(self.profile).widths_mm
        self.assertAlmostEqual(sum(widths), 5000, places=9)

    def test_pasting_a_copied_list_after_clear_restores_all_hidden_measurements(self):
        self.use_local_clipboard()
        self.entry.selection_range(0, "end")
        self.entry.event_generate("<<Copy>>")
        self.entry.delete(0, "end")
        self.entry.event_generate("<<Paste>>")
        self.assertEqual(self.profile.panel_widths, self.original)
        self.entry.event_generate("<<Undo>>")
        self.assertEqual(self.entry.get(), "")
        self.entry.event_generate("<<Redo>>")
        self.assertEqual(self.profile.panel_widths, self.original)

    def use_local_clipboard(self):
        # Substitute only this test interpreter's clipboard commands.
        # No system clipboard contents are read or replaced.
        clipboard = []

        def capture(action, *args):
            if action == "clear":
                clipboard.clear()
            if action == "append":
                clipboard.append(args[-1])
            if action == "get":
                return "".join(clipboard)
            return ""

        self.app.tk.createcommand("clipboard", capture)
        self.app.tk.createcommand("::tk::GetSelection", lambda *_: "".join(clipboard))
        return clipboard

    def test_copy_and_cut_transfer_exact_measurements_between_layouts(self):
        clipboard = self.use_local_clipboard()
        self.entry.selection_range(2, 13)
        self.entry.event_generate("<<Copy>>")
        self.assertEqual("".join(clipboard), ".442 25.44242")
        self.entry.selection_range(0, "end")
        self.entry.event_generate("<<Cut>>")
        self.assertEqual(self.entry.get(), "")
        self.assertEqual("".join(clipboard), self.original)
        self.app._show_panel_widths("50 50")
        self.entry.selection_range(0, "end")
        self.entry.event_generate("<<Paste>>")
        self.assertEqual(self.entry.get(), "25.442 25.442 30")
        self.assertEqual(self.profile.panel_widths, self.original)
        self.entry.event_generate("<<Undo>>")
        self.assertEqual(self.profile.panel_widths, "50 50")

    def test_pasting_over_identical_labels_transfers_actual_values_and_pixels(self):
        self.use_local_clipboard()
        self.app._show_panel_widths("25.442 30")
        self.entry.selection_range(0, "end")
        self.entry.event_generate("<<Copy>>")
        self.app.format_var.set("TIFF")
        self.app.dpi_var.set("300")
        self.insert(self.app, "second")
        self.app.on_tree_select()
        other = self.app._profiles[self.app._active_iid]
        self.app._show_panel_widths("25.44242 30")
        self.app.format_var.set("TIFF")
        self.app.dpi_var.set("300")
        self.assertEqual(self.entry.get(), "25.442 30")
        self.entry.selection_range(0, "end")
        self.entry.event_generate("<<Paste>>")
        self.assertEqual(other.panel_widths, self.profile.panel_widths)
        self.entry.event_generate("<<Undo>>")
        self.assertEqual(other.panel_widths, "25.44242 30")
        self.entry.event_generate("<<Redo>>")
        self.app.on_start()
        self.wait_for_export()
        for stem in ("panel", "second"):
            for i, width in enumerate((300, 355), 1):
                with Image.open(self.root / "output" / f"{stem}_{i}.tif") as im:
                    self.assertEqual(im.width, width)

    def test_external_text_after_clear_uses_clipboard_instead_of_hidden_values(self):
        clipboard = self.use_local_clipboard()
        clipboard.append(self.entry.get())
        self.entry.delete(0, "end")
        self.entry.event_generate("<<Paste>>")
        self.assertEqual(self.profile.panel_widths, "25.442 25.442 30")
        self.entry.event_generate("<<Undo>>")
        self.entry.event_generate("<<Undo>>")
        self.assertEqual(self.profile.panel_widths, self.original)

    def test_paste_replacing_selection_is_one_undo_step(self):
        clipboard = self.use_local_clipboard()
        clipboard.append("28")
        for before, start, end, after in (
            ("35 25 40", 3, 5, "35 28 40"),
            (self.original, 7, 13, "25.44224 28 30"),
            (self.original, 3, 6, "25.28 25.44242 30"),
        ):
            with self.subTest(before=before, start=start):
                self.app._show_panel_widths(before)
                self.entry.selection_range(start, end)
                self.entry.event_generate("<<Paste>>")
                self.assertEqual(self.profile.panel_widths, after)
                self.entry.event_generate("<<Undo>>")
                self.assertEqual(self.profile.panel_widths, before)
                self.assertEqual(self.app.panel_count_var.get(), "3")
                self.entry.event_generate("<<Redo>>")
                self.assertEqual(self.profile.panel_widths, after)

    def test_undo_redo_restore_unrounded_values_and_cannot_cross_rows(self):
        self.entry.delete(7, 14)
        self.entry.event_generate("<<Undo>>")
        self.assertEqual(self.profile.panel_widths, self.original)
        self.entry.event_generate("<<Redo>>")
        self.assertEqual(self.profile.panel_widths, "25.44224 30")
        self.insert(self.app, "another")
        self.app.on_tree_select()
        self.assertEqual(self.entry.get(), "100")
        self.entry.event_generate("<<Undo>>")
        self.assertEqual(self.entry.get(), "100")

    def test_set_rejects_negative_or_zero_width_even_if_total_is_positive(self):
        for bad in ("100 -50", "0 100", "40, -3, 50", "20 nan", "inf 20"):
            with self.subTest(widths=bad), patch("artboard_cutter_gui_advanced.messagebox.showerror"):
                self.app.widths_var.set(bad)
                self.app.panel_count_var.set("2")
                self.app.set_panel_count_button.invoke()
                self.assertEqual(self.entry.get(), bad)
                self.assertEqual(self.profile.panel_widths, bad)

    def wait_for_export(self):
        end = time.monotonic() + 10
        while self.app._export_running and time.monotonic() < end:
            self.app.update()
            time.sleep(0.01)
        self.assertFalse(self.app._export_running)

    def test_start_never_exports_a_pending_panel_count(self):
        self.app.widths_var.set("35 65")
        self.app.panel_count_var.set("3")
        with patch("artboard_cutter_gui_advanced.messagebox.showerror"):
            self.app.start_export_button.invoke()
            self.wait_for_export()
        self.assertEqual(self.profile.panel_widths, "35 65")
        self.assertEqual(self.app.panel_count_var.get(), "3")
        self.assertFalse((self.root / "output").exists())
        self.assertIn("Set", self.app.status_var.get())
        self.app.set_panel_count_button.invoke()
        self.app.start_export_button.invoke()
        self.wait_for_export()
        self.assertEqual(len(list((self.root / "output").glob("*.pdf"))), 3)

    def test_activity_log_uses_field_labels_while_job_retains_exact_split(self):
        self.app.widths_var.set("2257.383")
        self.app.panel_count_var.set("3")
        self.app.set_panel_count_button.invoke()
        self.app.export_mode_vector.invoke()
        self.assertEqual(self.entry.get(), "752.461 752.461 752.461")
        exact = self.profile.panel_widths
        self.app.start_export_button.invoke()
        self.wait_for_export()
        self.assertIn("Widths: 752.461, 752.461, 752.461 mm", self.app.log.get("1.0", "end"))
        self.assertEqual(self.profile.panel_widths, exact)
        self.assertEqual(len(list((self.root / "output").glob("*.pdf"))), 3)

    def test_retry_checks_pending_count_before_changing_queue_selection(self):
        self.app.widths_var.set("35 65")
        self.profile.output_status = "Error"
        self.profile.selected = False
        self.app.panel_count_var.set("4")
        with patch("artboard_cutter_gui_advanced.messagebox.showerror"):
            self.app.on_retry_failed()
            self.wait_for_export()
        self.assertFalse(self.profile.selected)
        self.assertEqual(self.profile.output_status, "Error")
        self.assertFalse((self.root / "output").exists())

    def test_import_selecting_another_row_keeps_pending_count_and_blocks_start(self):
        self.app.widths_var.set("35 65")
        other = self.root / "other.pdf"
        make_grid_pdf(other, 50, 50)
        self.app._add_file_item(str(other))
        self.app.panel_count_var.set("3")
        end = time.monotonic() + 10
        while self.app._pending_import_paths and time.monotonic() < end:
            self.app.update()
            time.sleep(0.01)
        self.app.update()
        self.assertIsNot(self.app._profiles[self.app._active_iid], self.profile)
        with patch("artboard_cutter_gui_advanced.messagebox.showerror") as error:
            self.app.on_start()
            self.wait_for_export()
        error.assert_called_once()
        self.assertFalse((self.root / "output").exists())
        self.assertIs(self.app._profiles[self.app._active_iid], self.profile)
        self.assertEqual(self.app.panel_count_var.get(), "3")
        self.assertEqual(self.entry.get(), "35 65")
        self.app.on_set_panel_count()
        self.app.on_start()
        self.wait_for_export()
        self.assertEqual(len(list((self.root / "output").glob("*.pdf"))), 3)

    def test_pending_counts_survive_row_switch_job_and_retry(self):
        self.profile.selected = False
        self.profile.output_status = "Error"
        self.app.panel_count_var.set("")
        self.insert(self.app, "second")
        self.app.on_tree_select()
        self.app.panel_count_var.set("4")
        path = self.root / "pending.artboard-job"
        save_job(path, list(self.app._profiles.values()))
        self.assertEqual([p.pending_panel_count for p in load_job(path)], ["", "4"])
        with patch("artboard_cutter_gui_advanced.messagebox.showerror") as error:
            self.app.on_retry_failed()
            self.wait_for_export()
        error.assert_called_once()
        self.assertFalse(self.profile.selected)
        self.assertEqual(self.app.panel_count_var.get(), "")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["profiles"][0]["pending_panel_count"] = []
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "pending_panel_count"):
            load_job(path)

    def test_ctrl_enter_ignores_pending_count_of_unchecked_row_like_start(self):
        self.app.widths_var.set("35 65")
        self.insert(self.app, "inactive", selected=False)
        self.app.on_tree_select()
        self.app.panel_count_var.set("3")
        self.app._export_from_panel_count(None)
        self.wait_for_export()
        self.assertEqual(len(list((self.root / "output").glob("*.pdf"))), 2)
        self.assertEqual(self.app.panel_count_var.get(), "3")

    def test_import_and_reset_export_full_source_size_with_compact_labels(self):
        source = self.root / "precision.pdf"
        make_grid_pdf(source, 25.44242, 25.44242)
        [original] = create_artwork_profiles(source, dpi="300", export_format="TIFF")
        self.assertEqual(float(original.panel_widths), original.original_width_mm)
        self.assertEqual(float(original.height_mm), original.original_height_mm)
        original.selected = True
        self.profile.selected = False
        self.app._insert_imported_profiles(str(source), [original], None, {})
        self.app.on_tree_select()
        self.app.widths_var.set("10 20")
        self.app.height_var.set("10")
        self.app.panel_count_var.set("5")
        self.app.on_reset_size()
        self.assertEqual(self.entry.get(), "25.442")
        self.assertEqual(self.app.height_var.get(), "25.442")
        self.assertEqual(self.app.panel_count_var.get(), "1")
        self.app.on_start()
        self.wait_for_export()
        with Image.open(self.root / "output" / "precision_1.tif") as im:
            self.assertEqual(im.size, (301, 301))
        self.app.height_var.set("25.442")
        self.assertEqual(original.height_mm, "25.442")
