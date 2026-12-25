"""Export a generated print queue in both desktop applications and compare every panel."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from time import monotonic, sleep

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.ui_reference import RELEASE, reference_window


def fixture(folder: Path, copies: int) -> Path:
    """Ten distinct jobs per set. Use one immutable saved queue for both workers."""
    from src.artboard_cutter_core.jobs import save_job
    from src.artboard_cutter_core.profiles import create_artwork_profiles

    folder.mkdir()
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    profile = folder / "Proof.icc"
    profile.write_bytes(icc)
    y, x = np.mgrid[:128, :232]
    image = Image.fromarray(np.stack((x, y * 2, (x + y) % 256), axis=-1).astype("uint8"))
    image.save(folder / "Picture.jpg", quality=87, icc_profile=icc)
    image.putalpha(Image.fromarray(((x * 3 + y) % 256).astype("uint8")))
    image.save(folder / "Transparent.png", icc_profile=icc)
    alpha = ((x * 821 + y * 751) % 65536).astype("uint16")
    rgb = np.asarray(image.convert("RGB"), dtype="uint16") * 257
    for tag in ("assocalpha", "unassalpha"):
        samples = (rgb.astype("uint32") * alpha[:, :, None] + 32767) // 65535 if tag == "assocalpha" else rgb
        rgba = np.dstack((samples, alpha)).astype("uint16")
        tifffile.imwrite(folder / f"{tag}.tif", rgba, photometric="rgb", extrasamples=tag,
                         iccprofile=icc, compression="lzw", rowsperstrip=16)
    with fitz.open() as pdf:
        visible = pdf.add_ocg("Artwork", on=True)
        hidden = pdf.add_ocg("Notes", on=False)
        for i in range(2):
            page = pdf.new_page(width=360, height=180)
            page.draw_rect(page.rect, color=None, fill=(.1, .4, .7), oc=visible)
            page.insert_text((30, 90), f"Panel proof {i+1}", fontsize=30, color=(1, 1, 1))
            page.draw_rect((0, 0, 120, 180), color=None, fill=(1, 0, 0), oc=hidden)
            if i:
                page.set_rotation(90)
        pdf.save(folder / "Vector.pdf")
    jobs = []
    cases = [
        ("Vector.pdf", 0, "Lossless", "RGB", "Off"),
        ("Vector.pdf", 1, "PDF", "RGB", "Convert"),
        ("assocalpha.tif", 0, "Lossless", "RGB", "Off"),
        ("unassalpha.tif", 0, "Lossless", "RGB", "Off"),
        ("Picture.jpg", 0, "Lossless", "RGB", "Off"),
        ("Transparent.png", 0, "Lossless", "RGB", "Off"),
        ("Transparent.png", 0, "TIFF", "RGB", "Embed only"),
        ("Vector.pdf", 0, "JPG", "CMYK", "Off"),
        ("assocalpha.tif", 0, "TIFF", "CMYK", "Off"),
        ("Picture.jpg", 0, "JPG", "RGB", "Convert"),
    ]
    for batch in range(copies):
        inputs = {}
        for case, (name, index, fmt, color, mode) in enumerate(cases):
            if name not in inputs:
                source = folder / f"{batch+1:03d}_{name}"
                shutil.copyfile(folder / name, source)
                inputs[name] = create_artwork_profiles(source)
            lossless = fmt == "Lossless"
            profile_row = replace(
                inputs[name][index], output_name=f"Wall_{batch+1:03d}_{case:02d}",
                panel_widths="30.000047 32.333333333333336 27.666619666666666", height_mm="37",
                bleed_mm="4", overlap_mm="4", overlap_mode="Left" if case % 2 else "Shared",
                overlap_marks=case != 4, overlap_mark_opacity="37", dpi="150", selected=True,
                export_mode="PDF Preserve" if lossless else "Raster", export_format="PDF" if lossless else fmt,
                color_mode=color, icc_mode=mode, icc_profile_path=str(profile) if mode != "Off" else "",
                rendering_intent="Relative Colorimetric",
            )
            profile_row.apply_export_mode_rules()
            jobs.append(profile_row)
    job = folder / "Production.artboard-job"
    save_job(job, jobs)
    return job


def drive(name, job, out, gui):
    """Use real queue, preflight and worker callbacks. Approve only the expected fresh outputs."""
    questions, failures = [], []
    expected = ["Non-uniform artwork stretch", "Export preflight"] if name == "tk" else []  # the Qt window doesn't ask
    approved = None

    def respond(title, text, **kwargs):
        nonlocal approved
        questions.append(title)
        if title == "Export preflight":
            approved = monotonic()
        return title in expected

    def fail(title, text, **kwargs):
        failures.append(f"{title}: {text}")
        return False

    def wait_for(predicate, *, ticks=None):
        deadline = monotonic() + 240
        while not predicate():
            pump()
            if ticks is not None:
                ticks.append(monotonic())
            if failures or monotonic() >= deadline:
                raise RuntimeError(f"Worker stopped or timed out: {failures}")
            sleep(.002)
        pump()

    if name == "tk":
        gui.messagebox.askyesno = respond
        gui.messagebox.showerror = gui.messagebox.showwarning = fail
        win = gui.App()
        pump = win.update
        win.geometry("1300x865+12+12")
        win.update()
        win._show_drawer("queue")
        if not win.load_job_path(job):
            raise ValueError(f"Could not load job: {failures}")
        wait_for(lambda: win._bg_preview_im is not None)
        win.outdir_var.set(str(out))
        export, profiles, close = win.on_start, win._profiles, win._close_cleanly

        def done():
            return not win._export_running
    else:
        from PySide6.QtWidgets import QApplication, QMessageBox

        from src.artboard_cutter_ui.window import Studio

        app = QApplication([])
        app.setStyle("Fusion")
        win = Studio()
        win.ask_save_changes = lambda: QMessageBox.StandardButton.Discard
        win.confirm = respond
        win.message = fail
        pump = app.processEvents
        win.resize(1300, 865)
        win.move(12, 12)
        win.show()
        win.drawer.show_panel("queue")
        win.load_job_path(job)
        wait_for(lambda: not win.workers.pending)
        win.set_directory(out)
        export, profiles, close = win.run.click, win.profiles, win.close

        def done():
            return not win.busy and not win.workers.pending

    # Track gaps between returns of the main event pump, including the click,
    # preflight, publication, and the same 2 ms polling pause in both drivers.
    ticks = [monotonic()]
    export()
    wait_for(done, ticks=ticks)
    ticks.append(monotonic())
    elapsed = ticks[-1] - ticks[0]
    gaps = sorted((b - a) * 1000 for a, b in pairwise(ticks))
    errors = [(p.file_name, p.output_status) for p in profiles.values() if p.output_status != "Done"]
    approved = approved or ticks[0]
    close()
    if name == "qt":
        wait_for(lambda: win._closed)
    if errors or failures or questions != expected:
        raise RuntimeError(f"Export mismatch: questions {questions}, failures {failures}, unfinished {errors}")
    return {
        "jobs": len(profiles), "export_seconds": round(elapsed, 3), "prompts": questions,
        "before_approval_seconds": round(approved - ticks[0], 3),
        "after_approval_seconds": round(ticks[-1] - approved, 3),
        "event_loop": {
            "intervals": len(gaps), "p95_ms": round(gaps[math.ceil(len(gaps) * .95) - 1], 2),
            "max_ms": round(gaps[-1], 2), "over_50_ms": sum(gap > 50 for gap in gaps),
        },
    }


def pdf_structure(path):
    with fitz.open(path) as pdf:
        if pdf.page_count != 1:
            raise ValueError(f"Unexpected page count: {path}")
        page = pdf[0]
        objects = []
        for number in range(1, pdf.xref_length()):
            stream = pdf.xref_stream_raw(number) if pdf.xref_is_stream(number) else b""
            objects.append((pdf.xref_object(number), hashlib.sha256(stream).digest()))
        pixmap = page.get_pixmap(dpi=120, alpha=False)
        return (tuple(page.mediabox), tuple(page.trimbox), tuple(page.cropbox), page.rotation,
                objects, pixmap.width, pixmap.height, pixmap.samples)


def poppler(path, target):
    subprocess.run([shutil.which("pdftoppm"), "-singlefile", "-r", "120", str(path), str(target)],
                   check=True, timeout=25, capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return target.with_suffix(".ppm").read_bytes()


def raster(path):
    with Image.open(path) as im:
        return im.size, im.mode, im.info.get("dpi"), im.info.get("icc_profile"), im.tobytes()


def without_id(data):
    """Only ignore the two generated strings in a classic PDF trailer.

    The PDF writer can choose literal strings (with escapes) or hexadecimal
    strings for either ID. Never normalize an artwork or metadata stream.
    """
    prefix, separator, trailer = data.rpartition(b"trailer")
    if not separator:
        return data
    string = rb"(?:<[A-Fa-f0-9]{32}>|\((?:\\.|[^()\\])*\))"
    ids = rb"/ID\s*\[\s*" + string + rb"\s*" + string + rb"\s*\]"
    return prefix + separator + re.sub(ids, b"", trailer, count=1, flags=re.DOTALL)


def run_once(job, name, directory, release_reference):
    directory.mkdir()
    run = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--worker", name, str(job), str(directory),
         *(["--release-reference"] if release_reference else [])],
        cwd=ROOT, env=dict(os.environ, LOCALAPPDATA=str(directory.with_name(directory.name + "-settings"))),
        capture_output=True, text=True, timeout=300, check=False,
    )
    if run.returncode:
        raise RuntimeError(f"{name} failed: {run.stderr[-2000:]}")
    return json.loads(run.stdout.strip().splitlines()[-1])


def panel_digests(directory):
    """Compare every repeat to the first run, retaining the originals for dual-reader tests."""
    fingerprints = {}
    for path in directory.iterdir():
        data = path.read_bytes()
        if path.suffix == ".pdf":
            data = without_id(data)
        fingerprints[path.name] = hashlib.sha256(data).hexdigest()
    return fingerprints


def compare(root, copies, *, require_poppler=False, release_reference=False, repeats=1):
    use_poppler = bool(shutil.which("pdftoppm"))
    if require_poppler and not use_poppler:
        raise RuntimeError("Install pdftoppm to run comparison in both readers.")
    job = fixture(root / "inputs", copies)
    report = {"reference": RELEASE if release_reference else "Tk fixture with working tree engine"}
    extensions = ["pdf"] * 6 + ["tif", "jpg", "tif", "jpg"]
    expected = {f"Wall_{batch+1:03d}_{case:02d}_{panel}.{ext}"
                for batch in range(copies) for case, ext in enumerate(extensions) for panel in range(1, 4)}
    results = {"tk": [], "qt": []}
    reference = None
    report["orders"] = []
    for index in range(repeats):
        order = ("qt", "tk") if index % 2 else ("tk", "qt")
        report["orders"].append(order)
        for name in order:
            directory = root / (name if not index else f"{name}-{index + 1}")
            result = run_once(job, name, directory, release_reference)
            if result["jobs"] != copies * 10:
                raise AssertionError(f"Incomplete {name} queue")
            results[name].append(result)
            found = panel_digests(directory)
            if set(found) != expected:
                raise AssertionError(f"{name} output names differ: {set(found) ^ expected}")
            if reference is None:
                reference = found
            elif index and found != reference:
                mismatch = next(f for f in sorted(expected) if reference[f] != found[f])
                raise AssertionError(f"{mismatch} changed on {name} run {index + 1}")
    for name, runs in results.items():
        report[name] = {
            "jobs": copies * 10,
            "median_export_seconds": round(statistics.median(r["export_seconds"] for r in runs), 4),
            "runs": runs,
        }
    counts = {"panels": len(expected), "identical_files": 0, "pdf_id_only": 0,
              "mupdf": 0, "poppler": 0, "jpg": 0, "tif": 0}
    for name in sorted(expected):
        before, after = root / "tk" / name, root / "qt" / name
        first, second = before.read_bytes(), after.read_bytes()
        if first == second:
            counts["identical_files"] += 1
        elif name.endswith(".pdf"):
            if without_id(first) != without_id(second):
                index = next((i for i, (a, b) in enumerate(zip(first, second, strict=False)) if a != b), 0)
                raise AssertionError(f"{name} changed beyond the PDF ID at {index}: "
                                     f"{first[max(0,index-24):index+70]!r} {second[max(0,index-24):index+70]!r}")
            counts["pdf_id_only"] += 1
        else:
            raise AssertionError(f"Raster bytes changed: {name}")
        if name.endswith(".pdf"):
            if pdf_structure(before) != pdf_structure(after):
                raise AssertionError(f"PDF objects, page boxes, streams or MuPDF pixels changed: {name}")
            counts["mupdf"] += 1
            if use_poppler:
                if poppler(before, root / "before") != poppler(after, root / "after"):
                    raise AssertionError(f"Poppler pixels changed: {name}")
                counts["poppler"] += 1
        else:
            if raster(before) != raster(after):
                raise AssertionError(f"Raster content, mode, DPI or ICC changed: {name}")
            counts[after.suffix[1:]] += 1
    report["matching"] = counts
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--copies", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=1, help="Fresh runs per UI, alternating execution order")
    parser.add_argument("--worker", nargs=3, help=argparse.SUPPRESS)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--require-poppler", action="store_true")
    parser.add_argument("--release-reference", action="store_true", help="Use v1.4.0 from local Git history")
    args = parser.parse_args()
    if args.worker:
        name, job, out = args.worker
        if name not in {"tk", "qt"} or any(Path(out).iterdir()):
            raise ValueError("Expected a new comparison directory and a known UI")
        with reference_window(args.release_reference) if name == "tk" else nullcontext() as gui:
            print(json.dumps(drive(name, Path(job), Path(out), gui)))
        return
    if args.copies < 1 or args.repeats < 1:
        parser.error("Choose a positive number of sets and repeats")
    with tempfile.TemporaryDirectory() as temp:
        report = compare(Path(temp), args.copies, require_poppler=args.require_poppler,
                         release_reference=args.release_reference, repeats=args.repeats)
    print(json.dumps(report, indent=2))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
