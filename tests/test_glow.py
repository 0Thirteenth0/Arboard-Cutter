"""Blue, green and warning glows, the trail behind moving artboards, and glows that move by themselves."""
import time
from unittest.mock import PropertyMock, patch

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QMouseEvent, QPainter, QRegion
from PySide6.QtWidgets import QWidget

from src.artboard_cutter_core.settings import load_settings
from src.artboard_cutter_ui import ticker
from src.artboard_cutter_ui.effects import Effects
from src.artboard_cutter_ui.glow import GLOWS, REACH, Trail, around, draw_light
from tests.qt_case import DesktopCase


class GlowTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.moving = self.enterContext(patch("src.artboard_cutter_ui.canvas.client_animation_enabled", return_value=True))
        self.quiet = self.enterContext(patch.object(Effects, "_paused", return_value=True))  # until a test wants it

    def open(self, count=3, **changes):
        w = self.w
        w.resize(1300, 865)
        keys = self.queue(*(self.row(self.png(f"Wall {i}"), panel_widths="100", height_mm="100", **changes) for i in range(count)))
        self.wait(lambda: len(w.canvas.cache.pictures) == count)
        w.pick_boards(set())
        self.wait()
        return keys

    def box(self, key):
        c = self.w.canvas
        return c.scene.rect(key, c.scale, c._center() + c.pan)

    def picture(self):
        c = self.w.canvas
        image = QImage(c.size(), QImage.Format.Format_RGB32)
        c.render(image, QPoint(), QRegion(c.rect()), QWidget.RenderFlag.DrawWindowBackground)
        return image

    def mouse(self, kind, pos, button, buttons):
        c = self.w.canvas
        event = QMouseEvent(kind, pos, c.mapToGlobal(pos), button, buttons, Qt.KeyboardModifier.NoModifier)
        {QEvent.Type.MouseButtonPress: c.mousePressEvent, QEvent.Type.MouseMove: c.mouseMoveEvent,
         QEvent.Type.MouseButtonRelease: c.mouseReleaseEvent}[kind](event)

    def drag(self, key, *steps):
        """Press on an artboard and move it. It is still held at the end."""
        self.start = self.box(key).center()
        self.mouse(QEvent.Type.MouseButtonPress, self.start, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        for step in steps:
            self.mouse(QEvent.Type.MouseMove, self.start + QPointF(*step), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)

    def test_blue_until_it_is_exported_then_green_until_it_changes(self):
        w = self.w
        a, b = self.open(2)
        glow = w.canvas.scene.glow
        self.assertEqual([glow(a), glow(b)], ["regular", "regular"])
        w.tree.replace_checked({a})
        w.export()
        self.wait()
        self.assertEqual([glow(a), glow(b)], ["done", "regular"])
        w.canvas.hovered_board = None
        w.canvas.effects.on = False  # its light would brighten the spot, depending on the size of the window
        for key in (a, b):
            box = self.box(key)
            w.pick_boards(set())
            color = self.picture().pixelColor(round(box.left()) - 2, round(box.center().y())).name()
            self.assertEqual(color, GLOWS[glow(key)])
        w.pick_board(a)
        self.wait()
        w.height_edit.setText("90")
        w._commit()
        self.assertEqual(glow(a), "regular")
        w.canvas.scene.levels = {a: "warning"}
        w.canvas.scene.exported = frozenset({a})
        self.assertEqual(glow(a), "warning")

    def test_nothing_stays_behind_a_dragged_artboard(self):
        """What the canvas repaints during a drag must cover everything that changed, or a shadow is left."""
        c = self.w.canvas
        for trails in (False, True):
            for selected in (False, True):
                with self.subTest(trails=trails, selected=selected):
                    key = self.open()[0]
                    c.scene.levels = {key: "severe"}
                    c.effects.on = trails
                    if selected:
                        c.selected_boards = frozenset({key})
                    self.drag(key, (10, 10), (12, 11))
                    image = self.picture()
                    changed = []
                    now = time.perf_counter()
                    with patch.object(c, "update", lambda *a: changed.append(QRegion(*a) if a else QRegion(c.rect()))), \
                            patch("src.artboard_cutter_ui.glow.perf_counter", side_effect=lambda: now), \
                            patch.object(c.trail_frame, "start"):
                        for x, y in ((30, 14), (80, 40), (150, 90), (141, 160), (60, 170), (20, 60)):
                            now += .016
                            changed.clear()
                            self.mouse(QEvent.Type.MouseMove, self.start + QPointF(x, y), Qt.MouseButton.NoButton,
                                       Qt.MouseButton.LeftButton)
                            for region in changed:
                                part = self.picture()
                                with QPainter(image) as p:
                                    p.setClipRegion(region)
                                    p.drawImage(0, 0, part)
                            self.assertEqual(image, self.picture(), (x, y))
                    c.cancel_drag()
                    c.trail.clear()

    def test_the_trail_has_the_color_of_the_glow_and_ends(self):
        c = self.w.canvas
        key, *_ = self.open()
        plain = self.picture()
        c.scene.exported = frozenset({key})
        self.drag(key, (0, 10), (0, 60), (0, 160))
        self.assertTrue(c.trail.alive())
        box = self.box(key)
        spot = QPoint(round(box.center().x()), round(box.top()) - 40)
        color = self.picture().pixelColor(spot)
        self.assertGreater(color.green(), color.red() + 15)
        self.assertGreater(color.green(), color.blue())
        self.wait(lambda: not c.trail.alive())
        self.wait(lambda: not c.trail_frame.isActive())
        self.assertEqual(self.picture().pixelColor(spot).name(), c.colors["desk"].lower())
        c.cancel_drag()
        c.scene.exported = frozenset()
        self.assertEqual(self.picture(), plain)

    def test_a_trail_stays_in_place_after_the_drop_and_goes_when_zooming(self):
        c = self.w.canvas
        key, *_ = self.open()
        self.drag(key, (0, 10), (0, 60), (0, 160))
        self.mouse(QEvent.Type.MouseButtonRelease, self.start + QPointF(0, 160), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
        self.assertEqual(c.trail.view, c._view_key)
        self.picture()
        self.assertTrue(c.trail.boxes)
        c.zoom_by(1.3)
        self.picture()
        self.assertFalse(c.trail.boxes)

    def test_no_trail_when_switched_off_or_when_windows_has_no_animations(self):
        w = self.w
        key, *_ = self.open()
        w.set_glow_effects(False)
        self.assertFalse(load_settings().glow_effects)
        self.drag(key, (0, 10), (0, 90))
        self.assertFalse(w.canvas.trail.boxes)
        w.canvas.cancel_drag()
        w.set_glow_effects(True)
        self.assertTrue(load_settings().glow_effects)
        self.moving.return_value = False
        self.drag(key, (0, 10), (0, 90))
        self.assertFalse(w.canvas.trail.boxes)
        w.canvas.cancel_drag()

    def test_a_trail_keeps_little_and_fades_evenly(self):
        trail = Trail()
        trail.begin([(QRectF(200, 10, 40, 40), "regular")], None)
        now = time.perf_counter()
        for i in range(500):
            trail.move(QPointF(-i / 3, 0), now + i / 1000)
        self.assertLess(len(trail.places), 300)
        image = QImage(300, 60, QImage.Format.Format_RGB32)
        image.fill(0)
        with QPainter(image) as p:
            trail.paint(p, QRectF(image.rect()), now + .5)
        left = 200 - 499 / 3 + 44
        blues = [image.pixelColor(round(left + d), 30).blue() for d in range(0, 80, 5)]
        self.assertEqual(blues, sorted(blues, reverse=True))
        self.assertGreater(blues[0], 60)
        self.assertLess(blues[-1], 12)

    def test_a_frame_of_the_effects_repaints_enough_and_no_artwork(self):
        """The strips around the artboards must contain everything that changed since the last frame."""
        c = self.w.canvas
        a, b, _ = self.open()
        c.scene.levels = {a: "severe"}
        c.selected_boards = frozenset({b})
        c.update()
        self.wait()
        e = c.effects
        self.quiet.return_value = False
        for clock in (0, .13, .25, .3, .5, .74, .99):
            e.clock, e.places, e._last = clock * ticker.BREATH, {b: clock}, time.perf_counter() - .05
            e.sizes, e._moved = {a: e.size()}, {}
            clock = e.clock
            image = self.picture()
            with patch.object(c, "repaint") as repaint:
                e.tick()
            region, = repaint.call_args.args
            self.assertNotEqual(e.clock, clock)
            after = self.picture()
            self.assertNotEqual(image, after)
            with QPainter(image) as p:
                p.setClipRegion(region)
                p.drawImage(0, 0, after)
            self.assertEqual(image, after)
            inside = self.box(a).adjusted(3, 3, -3, -3).toRect()
            self.assertFalse(region.intersects(inside))
            # Artboards beside the strips are left out, and that must not show.
            c.effects.timer.stop()
            with patch.object(type(c), "_dirty", PropertyMock(return_value=region), create=True):
                part = self.picture()
            with QPainter(image) as p:
                p.setClipRegion(region)
                p.drawImage(0, 0, part)
            self.assertEqual(image, after)

    def test_the_light_is_faster_around_what_is_chosen(self):
        c = self.w.canvas
        a, b, d = self.open()
        e = c.effects
        c.scene.levels = {a: "warning"}
        c.hovered_board = None
        rows = lambda: {row[0]: row for row in e.rows()}
        self.assertFalse(any(row[3] for row in rows().values()))
        c.selected_boards = frozenset({a, b})
        self.assertEqual([rows()[k][3] for k in (a, b, d)], [True, True, False])
        self.quiet.return_value = False
        e._last = time.perf_counter() - .06
        e.tick()
        self.assertIsNone(e.look(a, "warning", True)[1])  # it breathes instead
        before = dict(e.places)
        for _ in range(4):
            e._last = time.perf_counter() - .06
            e.tick()
        way = around(self.box(b), True), around(self.box(d))
        fast, slow = ((e.places[k] - before[k]) % 1 * w for k, w in zip((b, d), way))
        self.assertAlmostEqual(slow / fast, ticker.OTHERS / ticker.FIRST, delta=.05)
        c.selected_boards, c.hovered_board = frozenset(), d
        self.assertEqual([rows()[k][3] for k in (a, b, d)], [False, False, True])
        c.selected_boards = frozenset(range(ticker.LIGHTS + 1)) | {a, b}
        self.assertFalse(rows()[b][3])  # too many are chosen
        e.on = False
        self.assertEqual(e.look(b, "regular", True), (None, None))

    def test_with_many_artboards_only_the_chosen_ones_move(self):
        c = self.w.canvas
        keys = self.open(4)
        c.hovered_board = None
        c.selected_boards = frozenset(keys[:1])
        self.quiet.return_value = False
        e = c.effects
        with patch.object(ticker, "MOST", 2):
            e.tick()
            self.assertTrue(e.still)
            self.assertIsNone(e.look(keys[1], "regular", False)[1])
            before = e.places[keys[0]]
            e._last = time.perf_counter() - .05
            e.tick()
            self.assertNotEqual(e.places[keys[0]], before)
        e.tick()
        self.assertFalse(e.still)
        with patch.object(ticker, "ROUND", 0):  # or when the computer is slow
            for _ in range(125):
                e.tick()
        self.assertTrue(e.still)
        c.selected_boards = frozenset(keys[:2])
        e.tick()
        self.assertFalse(e.still)

    def test_a_frame_looks_like_the_whole_canvas_painted_anew(self):
        """What lies over the glows comes from a picture then, and it must not be an old one."""
        c = self.w.canvas
        a, b, d = self.open()
        c.scene.levels = {a: "severe"}
        self.w.pick_boards({b})
        self.quiet.return_value = False
        e = c.effects
        c.hovered_board = None
        for step in range(12):
            if step == 4:
                c._view(c.zoom * 1.2, QPointF(30, 10))
                c.settle.stop()
            if step == 8:
                self.w.pick_boards({d})
                c.scene.levels = {b: "warning"}
            c.repaint()
            c.trail.clear()
            self.assertFalse(e.busy())
            for _ in range(9):
                e._last = time.perf_counter() - .1
                e.tick()
            e.timer.stop()
            frame = QImage(c.size(), QImage.Format.Format_RGB32)
            whole = self.picture()
            e._rows = sorted(e.rows(), key=lambda row: row[2] in ticker.BREATHING)
            region = e.zone(e._rows)
            self.assertTrue(e._keep(region))
            frame.fill(0)
            e._frame = region
            with QPainter(frame) as p:
                p.setClipRegion(region)
                self.assertTrue(e.paint(p, region))
            e._frame = None
            with QPainter(whole) as p:
                p.setClipRegion(QRegion(c.rect()) - region)
                p.fillRect(c.rect(), Qt.GlobalColor.black)
            pixels = [np.frombuffer(bytes(i.constBits()), "uint8").reshape(i.height(), -1, 4).astype(int) for i in (frame, whole)]
            self.assertLessEqual(abs(pixels[0] - pixels[1]).max(), 2, step)  # it is rounded twice in the picture

    def test_a_light_runs_evenly_and_smoothly_around_corners(self):
        c = self.w.canvas
        self.open()
        e = c.effects
        ways = [("small", QRectF(0, 0, 60, 90), "regular", True, False), ("large", QRectF(0, 0, 900, 400), "done", True, True)]
        before = {name: e._place(name) for name, *_ in ways}
        e._step(ways, [], .1)
        for name, box, _level, _first, selected in ways:
            self.assertAlmostEqual((e.places[name] - before[name]) * around(box, selected), ticker.FIRST / 10)
        box = QRectF(30, 30, 300, 200)

        def light(pixels):
            image = QImage(360, 260, QImage.Format.Format_RGB32)
            image.fill(0)
            with QPainter(image) as p:
                draw_light(p, box, "regular", pixels / around(box, True) % 1, True)
            return np.frombuffer(bytes(image.constBits()), "uint8").astype(int)

        step = ticker.FIRST / 60
        before = light(0)
        total = before.sum()
        for i in range(1, round(around(box, True) / step) + 1):
            now = light(i * step)
            self.assertLess(abs(now - before).max(), 26, i)  # no pixel jumps
            self.assertAlmostEqual(now.sum() / total, 1, delta=.1)  # and it is as bright everywhere
            before = now

    def test_effects_wait_during_gestures_and_never_take_much_time(self):
        c = self.w.canvas
        key, *_ = self.open()
        c.scene.levels = {key: "severe"}
        e = c.effects
        self.quiet.return_value = False
        with patch.object(c, "repaint") as repaint:
            self.drag(key, (0, 10), (0, 40))
            e.tick()
            repaint.assert_not_called()
            c.cancel_drag()
            c.trail.clear()
            c.settle.stop()
            e._last = time.perf_counter() - .06
            e.tick()
            repaint.assert_called_once()
            self.assertLessEqual(e.timer.interval(), ticker.FRAME)
            c.selected_boards = frozenset({key})
            c.scene.levels = {}
            e.cost = .005
            e.tick()
            self.assertAlmostEqual(e.timer.interval(), 20, delta=4)
            e.cost = .1  # one slow frame is nothing, but on a slow computer it stands still instead of slowing the program down
            e.tick()
            self.assertAlmostEqual(e.timer.interval(), 400, delta=20)
            for _ in range(9):
                e.cost = .1
                e.tick()
            self.assertEqual(e.timer.interval(), ticker.REST * 1000)

    def test_effects_pause_during_an_export_and_behind_other_programs(self):
        self.open()
        e = self.w.canvas.effects
        paused = self.real_paused
        with patch.object(ticker, "QGuiApplication") as app:
            app.applicationState.return_value = Qt.ApplicationState.ApplicationActive
            self.assertFalse(paused(e))
            self.w._exporting = True
            self.assertTrue(paused(e))
            self.w._exporting = False
            app.applicationState.return_value = Qt.ApplicationState.ApplicationInactive
            self.assertTrue(paused(e))

    real_paused = staticmethod(Effects._paused)

    def test_a_glow_fits_in_what_is_repainted(self):
        c = self.w.canvas
        key, *_ = self.open()
        c.scene.levels = {key: "severe"}
        c.selected_boards = frozenset({key})
        c.effects.clock = ticker.BREATH * (.5 - .195)  # as far out as it goes
        c.effects.sizes[key] = c.effects.size()
        self.assertAlmostEqual(c.effects.look(key, "severe", False)[0], 1)
        box = self.box(key).toAlignedRect()
        image = self.picture()
        desk = c.colors["desk"].lower()
        y = box.center().y()
        self.assertEqual(image.pixelColor(box.left() - REACH - 1, y).name(), desk)
        self.assertNotEqual(image.pixelColor(box.left() - REACH + 5, y).name(), desk)
