"""Compare visible Windows builds with python tools/benchmark_ui.py --json output/ui.json.

Times run from a programmatic input to the first completed preview update and
event-loop return with the expected state. These are application timings, not
display FPS or glass-to-glass input latency. They include layout delays but do
not wait for optional idle refinement after motion. Leave the windows visible.
"""

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.ui_reference import RELEASE, reference_window

SAMPLE = ROOT / "docs/examples/Harbor.pdf"
SIZES = [(1300, 865), (1840, 964)]
WARMUP = 4


def pump_until(ui, ready, operation):
    deadline = perf_counter() + 30
    while True:
        ui.pump()
        if ready():
            return
        if perf_counter() > deadline:
            raise TimeoutError(f"{operation} did not update the preview at {ui.size()}")


class TkWindow:
    def __init__(self, job, gui):
        w = self.window = gui.App()
        self.version = f"Tk {w.tk.call('info', 'patchlevel')}"
        self.canvas = w.preview_canvas
        self.pump = w.update
        self.fit = w._preview_fit
        self.zoom_by = w._preview_zoom_by
        self.set_height = w.height_var.set
        self.close = w.destroy
        self.frames = 0
        render = w._render_preview_canvas

        def count_frame(*args, **kwargs):
            render(*args, **kwargs)
            if w._bg_preview_tk is not None:
                self.frames += 1

        w._render_preview_canvas = count_frame
        w.theme_var.set("Dark Pro")
        w.update()
        w._show_drawer("queue")
        start = perf_counter()
        if not w.load_job_path(job):
            raise RuntimeError("Tk job load failed")
        w.on_tree_select()
        pump_until(self, self.ready, "Tk artwork import")
        self.load_ms = round((perf_counter() - start) * 1000, 2)
        self.keys = list(w._profiles)
        self.image = w._bg_preview_im

    def ready(self):
        return self.frames and self.window._bg_preview_tk is not None and self.window.files_tree.winfo_ismapped()

    def active(self, i):
        return self.window._active_iid == self.keys[i]

    def activate(self, i):
        w = self.window
        key = self.keys[i]
        w.files_tree.selection_set(key)
        w.files_tree.focus(key)
        w.files_tree.see(key)
        w.on_tree_select()

    def check_all(self, checked):
        (self.window.on_check_all if checked else self.window.on_uncheck_all)()

    def checked(self):
        return sum(p.selected for p in self.window._profiles.values())

    @property
    def profile(self):
        return self.window._profiles[self.window._active_iid]

    @property
    def zoom(self):
        return self.window._preview_zoom

    def resize(self, width, height):
        self.window.geometry(f"{width}x{height}+12+12")

    def size(self):
        # The outer window changes size before the debounced studio catches up.
        studio = self.window._studio
        return studio.winfo_width(), studio.winfo_height()

    def canvas_size(self):
        return self.canvas.winfo_width(), self.canvas.winfo_height()

    def seam_x(self):
        view = self.window._preview_view
        return view["x0"] + self.window._preview_edge_targets[0]["x_mm"] * view["scale"]

    def drag(self, action, x, y):
        event = {"press": "<ButtonPress-1>", "move": "<B1-Motion>", "release": "<ButtonRelease-1>"}
        self.canvas.event_generate(event[action], x=x, y=y)


class QtWindow:
    def __init__(self, job):
        from PIL import Image
        from PySide6.QtCore import qVersion
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication, QMessageBox

        from src.artboard_cutter_ui import window

        class ObservedCanvas(window.Canvas):
            # Do not count an empty canvas or the intermediate loading indicator.
            frames = 0
            last_image = None

            def paintEvent(self, event):
                super().paintEvent(event)
                if not self.image.isNull() and self.options:
                    self.last_image = self.image.cacheKey()
                    self.frames += 1

        self.app = QApplication([])
        self.app.setStyle("Fusion")
        self.version = f"Qt {qVersion()}"
        with patch.object(window, "Canvas", ObservedCanvas):
            self.window = window.Studio()
        self.canvas = self.window.canvas
        self.pump = self.app.processEvents
        self.fit = self.canvas.fit
        self.zoom_by = self.canvas.zoom_by
        self.set_height = self.window.height_edit.setText
        self.resize = self.window.resize
        self.window.ask_save_changes = lambda: QMessageBox.StandardButton.Discard
        self.close = self.window.close
        self.window.move(12, 12)
        self.window.show()
        self.window.set_theme("Dark Pro")
        self.window.drawer.show_panel("queue")
        self.pump()
        start = perf_counter()
        self.window.load_job_path(job)
        pump_until(self, self.ready, "Qt artwork import")
        self.load_ms = round((perf_counter() - start) * 1000, 2)
        self.keys = list(self.window.profiles)
        rgb = self.canvas.image.convertToFormat(QImage.Format.Format_RGB888)
        self.image = Image.frombytes("RGB", (rgb.width(), rgb.height()), rgb.constBits().tobytes(),
                                     "raw", "RGB", rgb.bytesPerLine())

    def ready(self):
        return (self.frames and not self.canvas.image.isNull() and
                self.canvas.last_image == self.canvas.image.cacheKey() and
                self.window.tree.isVisible() and self.window.windowHandle().isExposed())

    def active(self, i):
        return self.window.active == self.keys[i]

    def activate(self, i):
        self.window.tree.select_key(self.keys[i])

    def check_all(self, checked):
        self.window.tree.check(self.keys, checked)

    def checked(self):
        return len(self.window.tree.checked)

    @property
    def profile(self):
        return self.window.profile

    @property
    def frames(self):
        return self.canvas.frames

    @property
    def zoom(self):
        return self.canvas.zoom

    def size(self):
        return self.window.width(), self.window.height()

    def canvas_size(self):
        return self.canvas.width(), self.canvas.height()

    def seam_x(self):
        return self.canvas.seam_x(0)

    def drag(self, action, x, y):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent

        event = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove, "release": QEvent.MouseButtonRelease}
        point = QPointF(x, y)
        button = Qt.NoButton if action == "move" else Qt.LeftButton
        held = Qt.NoButton if action == "release" else Qt.LeftButton
        mouse = QMouseEvent(event[action], point, self.canvas.mapToGlobal(point), button, held, Qt.NoModifier)
        self.app.sendEvent(self.canvas, mouse)


def sweep(ui, width, height):
    """Follow a half-second diagonal drag, dropping superseded targets when busy."""
    sent = applied = step = 0
    frame = ui.frames
    painted = ui.size()
    start = perf_counter()
    while True:
        now = perf_counter()
        if now - start > 8:
            raise TimeoutError("Resize sweep did not reach the final size")
        due = min(30, int((now - start) * 60))
        if due > step:
            step = due
            target = width - 4 * step, height - 2 * step
            submitted = now
            ui.resize(*target)
            sent += 1
        ui.pump()
        if ui.frames != frame:
            frame = ui.frames
            size = ui.size()
            if size != painted:
                applied += 1
                painted = size
            if step == 30 and painted == target:
                end = perf_counter()
                return {
                    "targets": 30, "submitted": sent, "sizes_painted": applied,
                    "final_input_ms": round((end - submitted) * 1000, 2),
                    "lag_past_500ms": round((end - start) * 1000 - 500, 2),
                }


def benchmark(ui, width, height, count):
    def reset_view():
        ui.resize(width, height)
        pump_until(ui, lambda: ui.size() == (width, height), "Initial resize")
        ui.fit()
        ui.pump()

    def measure(name, values, apply, reached):
        samples = []
        for i in range(WARMUP + count):
            value = values[i % len(values)]
            frame = ui.frames
            start = perf_counter()
            apply(value)
            pump_until(ui, lambda f=frame, v=value: ui.frames > f and reached(v), name)
            if i >= WARMUP:
                samples.append(round((perf_counter() - start) * 1000, 3))
        metrics[name] = {
            "median_ms": round(statistics.median(samples), 2),
            "p95_ms": round(sorted(samples)[math.ceil(count * 0.95) - 1], 2),
            "samples_ms": samples,
        }

    reset_view()
    metrics = {}
    result = {"window": (width, height), "canvas": ui.canvas_size(), "timings": metrics}
    measure("resize", [(width - 20, height - 12), (width, height)],
            lambda size: ui.resize(*size), lambda size: ui.size() == size)
    reset_view()
    result["sweep"] = sweep(ui, width, height)
    reset_view()
    measure("zoom", [1.12, 1.12**2, 1.12, 1.0],
            lambda zoom: ui.zoom_by(zoom / ui.zoom), lambda zoom: math.isclose(ui.zoom, zoom))
    reset_view()
    measure("height", [1510, 1520, 1510, 1500],
            lambda height: ui.set_height(str(height)), lambda height: float(ui.profile.height_mm) == height)
    ui.set_height("1500")
    ui.pump()
    if hasattr(ui.canvas, "focus_artboard"):
        ui.window.show_inspector(True)
        ui.canvas.focus_artboard()
        ui.pump()
    x, y = round(ui.seam_x()), ui.canvas_size()[1] // 2
    ui.drag("press", x, y)
    ui.pump()
    measure("seam", [x + 5, x + 10, x + 5, x],
            lambda px: ui.drag("move", px, y), lambda px: abs(ui.seam_x() - px) < 1)
    ui.drag("move", x, y)
    ui.drag("release", x, y)
    ui.pump()
    if len(ui.keys) >= 2:
        ui.activate(0)
        pump_until(ui, ui.ready, "Initial row")
        measure("switch", [-1, 0], ui.activate, lambda i: ui.active(i) and ui.ready())
        samples = []
        for i in range(WARMUP + count):
            selected = i % 2 == 1
            start = perf_counter()
            ui.check_all(selected)
            ui.pump()
            samples.append(round((perf_counter() - start) * 1000, 3))
            if ui.checked() != (len(ui.keys) if selected else 0):
                raise ValueError("Queue selection failed")
        samples = samples[WARMUP:]
        metrics["check_all"] = {
            "median_ms": round(statistics.median(samples), 2),
            "p95_ms": round(sorted(samples)[math.ceil(count * 0.95) - 1], 2),
            "samples_ms": samples,
        }
        ui.check_all(True)
        ui.pump()
    return result


def worker(name, count, sizes, job, gui):
    ui = QtWindow(job) if name == "qt" else TkWindow(job, gui)
    try:
        if name == "qt":
            area = ui.app.primaryScreen().availableGeometry()
            sizes = list(dict.fromkeys(
                (min(w, area.width() - 48), min(h, area.height() - 80)) for w, h in SIZES
            ))
        p = ui.profile
        return {
            "toolkit": ui.version, "python": platform.python_version(), "preview_px": ui.image.size,
            "preview_sha256": hashlib.sha256(ui.image.tobytes()).hexdigest(),
            "load_ms": ui.load_ms, "jobs": len(ui.keys), "checked": ui.checked(),
            "layout": [p.panel_widths, p.height_mm, p.bleed_mm, p.overlap_mm, p.overlap_mode,
                       p.overlap_marks, p.overlap_mark_opacity, p.export_mode],
            "runs": [benchmark(ui, w, h, count) for w, h in sizes],
        }
    finally:
        ui.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=30, help="Measured inputs per interaction after 4 warm-ups")
    parser.add_argument("--json", type=Path, help="Save metrics and raw samples, e.g. output/ui.json")
    parser.add_argument("--worker", choices=["qt", "tk"], help=argparse.SUPPRESS)
    parser.add_argument("--sizes", default="[]", help=argparse.SUPPRESS)
    parser.add_argument("--job", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--jobs", type=int, default=100, help="Number of distinct local artwork copies")
    parser.add_argument("--release-reference", action="store_true", help="Use v1.4.0 from local Git history")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("Use a positive sample count")
    if args.worker:
        with tempfile.TemporaryDirectory() as profile:
            os.environ["LOCALAPPDATA"] = profile
            with reference_window(args.release_reference) if args.worker == "tk" else nullcontext() as gui:
                print(json.dumps(worker(args.worker, args.samples, json.loads(args.sizes), args.job, gui)))
        return

    if args.jobs < 1:
        parser.error("Use at least one job")
    from src.artboard_cutter_core.jobs import save_job
    from src.artboard_cutter_core.profiles import create_artwork_profiles

    with tempfile.TemporaryDirectory() as workspace:
        job = Path(workspace) / "Wall.artboard-job"
        profiles = []
        for number in range(args.jobs):
            path = job.with_name(f"Harbor_{number+1:04d}.pdf")
            shutil.copyfile(SAMPLE, path)
            p, = create_artwork_profiles(
                path, export_mode="PDF Preserve", bleed_mm="10", overlap_mm="40",
                overlap_mode="Shared", overlap_marks=True, overlap_mark_opacity="20",
            )
            p.selected = True
            p.panel_widths, p.height_mm = "1000 1000 1000", "1500"
            profiles.append(p)
        save_job(job, profiles)
        compare(args, job)


def compare(args, job):
    data = {"platform": platform.platform(), "sample": SAMPLE.name, "samples": args.samples}
    data["reference"] = RELEASE if args.release_reference else "Tk fixture with working tree engine"
    sizes = []
    for name in ("qt", "tk"):
        python = Path(sys.executable)
        if not python.is_file():
            raise FileNotFoundError(f"Missing interpreter: {python}")
        print(f"Testing {name}... Keep the window visible and leave it untouched.", flush=True)
        run = subprocess.run(
            [str(python), str(Path(__file__).resolve()), "--worker", name, "--samples", str(args.samples),
             "--sizes", json.dumps(sizes), "--job", str(job),
             *(["--release-reference"] if args.release_reference else [])],
            cwd=ROOT, check=True, text=True, stdout=subprocess.PIPE, timeout=240,
        )
        data[name] = json.loads(run.stdout)
        sizes = [row["window"] for row in data[name]["runs"]]

    if data["qt"]["jobs"] != args.jobs or data["qt"]["checked"] != args.jobs:
        raise ValueError("Incomplete job queue")
    for field in ("preview_px", "preview_sha256", "layout", "jobs", "checked"):
        if data["qt"][field] != data["tk"][field]:
            raise ValueError(f"Different test inputs for {field}: {data['qt'][field]} vs {data['tk'][field]}")
    print("Input to preview in ms (median / p95). Resize sweep shows distinct sizes observed out of 30 targets.")
    for name in ("tk", "qt"):
        print(data[name]["toolkit"], "jobs", data[name]["checked"], "loaded in", data[name]["load_ms"], "ms")
        for row in data[name]["runs"]:
            print("  Window", row["window"], "canvas", row["canvas"])
            for action, times in row["timings"].items():
                print(f"    {action:<8} {times['median_ms']:8.2f} / {times['p95_ms']:.2f}")
            trace = row["sweep"]
            print(f"    Sweep {trace['sizes_painted']}/30, {trace['submitted']} sent, "
                  f"last update {trace['lag_past_500ms']} ms past target")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
