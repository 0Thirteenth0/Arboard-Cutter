from src.artboard_cutter_core.profiles import ArtworkProfile
from tests.test_queue_safety import QueueWindowTestCase


class QueueDimensionTests(QueueWindowTestCase):
    def test_current_size_uses_total_content_width_and_retains_each_panel(self):
        app = self.window()
        for widths in ("101.6 101.6 101.6", "40, 120 144.8"):
            profile = ArtworkProfile(
                str(self.source), panel_widths=widths, height_mm="76.2", bleed_mm="5", overlap_mm="8",
                export_mode="PDF Preserve",
            )
            iid = app._insert_imported_profiles(str(self.source), [profile], None, {})
            app.on_tree_select()
            self.assertEqual(app.files_tree.set(iid, "current_size"), "304.8 x 76.2 mm")
            self.assertEqual(profile.panel_widths, widths)
            self.assertIn("PNG", app._lossless_note.cget("text"))

    def test_invalid_dimensions_do_not_show_a_misleading_total(self):
        for widths, height in (("10 -3", "4"), ("20 bad", "10"), ("1e308 1e308", "1"), ("10", "nan")):
            profile = ArtworkProfile(str(self.source), panel_widths=widths, height_mm=height)
            self.assertEqual(profile.current_size_label(), "-")
