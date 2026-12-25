"""Which glows move on the Artboard Cutter canvas. See ticker.py."""
from __future__ import annotations

from .controls import studio
from .ticker import LIGHTS, Ticker  # noqa: F401  (LIGHTS is also used by wires of other pages)


class Effects(Ticker):
    """Something else that moves on the canvas can share its clock: draw it for `clock` while `allowed`, and
    return where it is from the canvas's `moving_zone`."""

    def animated(self):
        return self.canvas.animated

    def exporting(self):
        return getattr(studio(self.canvas), "_exporting", False)

    def busy(self):
        c = self.canvas
        return bool(c.editing_gesture or c._pan_origin or c._panning or c.settle.isActive() or c.trail.alive()
                    or c.motion.state() == c.motion.State.Running)

    def more(self):
        return self.canvas.moving_zone()

    def set_on(self, on):
        if not on:
            self.canvas.trail.clear()
        super().set_on(on)

    def rows(self):
        c, scene, first = self.canvas, self.canvas.scene, self.chosen()
        if scene.multi:
            scale, center = c.scale, c._center() + c.pan
            boxes = [(k, scene.rect(k, scale, center)) for k in scene.rects]
        elif scene.active and c.options and not c.image.isNull():
            boxes = [(scene.active, c.page_rect())]
        else:
            boxes = []
        return [(k, box, scene.glow(k), k in first, k in c.highlighted_boards) for k, box in boxes]

    def chosen(self):
        """The artboards with the fast light."""
        c = self.canvas
        return self.first(c.selected_boards | {c.hovered_board}, (c.scene.active, c.hovered_board))

    def paint_desk(self, painter):
        self.canvas.paint_desk(painter)

    def paint_rest(self, painter, region):
        self.canvas.paint_rest(painter, region)

    def paint_text(self, painter, region):
        self.canvas.paint_names(painter, region)
