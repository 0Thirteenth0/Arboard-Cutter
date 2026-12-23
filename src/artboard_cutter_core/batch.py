"""Immutable job snapshots, filesystem preflight and cancellable batch export.

Workers receive detached plans and callbacks. They never read live queue fields.
"""
from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic

from .color_management import read_output_profile
from .crop import check_crop
from .cuts import build_layout
from .errors import ExportCancelled, error_message
from .export import ExportOptions, process_file
from .layout import parse_widths_list
from .lossless_png import inspect_lossless_png
from .lossless_tiff_pdf import inspect_lossless_tiff
from .modes import is_pdf_preserve_mode
from .output_io import (
    OutputPlan,
    build_output_paths,
    find_duplicate_paths,
    protect_sources,
)
from .overlap_marks import parse_mark_opacity
from .preflight import combined_disk_space_warning, estimate_export_job, format_bytes
from .profiles import ArtworkProfile, validate_output_name
from .validation import validate_export_values
from .workflow import PendingExportJob, ProfileExportValues

_logger = logging.getLogger("artboard_cutter.gui")
RETRY_STATES = frozenset({"Error", "Source missing", "Cancelled", "Processing", "Interrupted", "Pending"})


def validate_profile(profile: ArtworkProfile, *, preview=False) -> ProfileExportValues:
    if profile.pending_panel_count is not None and not preview:
        raise ValueError('Apply the panel count before exporting, or restore the current count.')
    bleed_mm = float(profile.bleed_mm)
    widths_mm = parse_widths_list(profile.panel_widths)
    height_mm = float(profile.height_mm)
    overlap_txt = profile.overlap_mm.strip()
    overlap_mm = (2 * bleed_mm) if overlap_txt == "" else float(overlap_txt)
    preserve_vectors = is_pdf_preserve_mode(profile.export_mode)
    dpi_txt = profile.dpi.strip()
    try:
        dpi = int(dpi_txt) if dpi_txt else None
    except ValueError as exc:
        if preserve_vectors:
            dpi = None
        else:
            raise ValueError("DPI must be a whole number.") from exc
    values = validate_export_values(
        output_name=profile.file_name,
        bleed_mm=bleed_mm,
        widths_mm=widths_mm,
        height_mm=height_mm,
        overlap_mm=overlap_mm,
        overlap_mode=profile.overlap_mode,
        dpi=dpi,
        export_format=profile.export_format,
        preserve_vectors=preserve_vectors,
        color_mode=profile.color_mode,
        vertical=profile.cuts is None,
    )
    if profile.cuts and not preview:
        build_layout(widths_mm, height_mm, bleed_mm, overlap_mm, values.overlap_mode, profile.cuts)
    if (
        not preview and not preserve_vectors
        and profile.icc_mode != "Off"
        and not profile.icc_profile_path.strip()
    ):
        raise ValueError("Choose a valid output ICC profile, or set ICC Handling to Off.")
    return ProfileExportValues(
        cuts=profile.cuts,
        crop=check_crop(profile.crop),
        bleed_mm=values.bleed_mm,
        widths_mm=values.widths_mm,
        height_mm=values.height_mm,
        overlap_mm=values.overlap_mm,
        overlap_mode=values.overlap_mode,
        overlap_marks=profile.overlap_marks,
        overlap_mark_opacity=parse_mark_opacity(profile.overlap_mark_opacity) if profile.overlap_marks else 0,
        dpi=values.dpi,
        export_format=values.export_format,
        preserve_vectors=values.preserve_vectors,
        color_mode=values.color_mode,
        icc_mode=profile.icc_mode,
        icc_profile_path=profile.icc_profile_path,
        rendering_intent=profile.rendering_intent,
    )


def freeze_job(key: str, profile: ArtworkProfile) -> PendingExportJob:
    return PendingExportJob(
        iid=key, source_path=Path(profile.file_path), output_name=profile.file_name,
        page_index=profile.source_page_index, values=validate_profile(profile),
    )


def export_options(job: PendingExportJob, directory: Path, plan=None, cancelled=None) -> ExportOptions:
    v = job.values
    return ExportOptions(
        cuts=v.cuts, crop=v.crop,
        output_name=job.output_name, page_index=job.page_index, output_root=directory,
        widths_mm=list(v.widths_mm), height_mm=v.height_mm, bleed_mm=v.bleed_mm,
        overlap_mm=v.overlap_mm, overlap_mode=v.overlap_mode, overlap_marks=v.overlap_marks,
        overlap_mark_opacity=v.overlap_mark_opacity, dpi=v.dpi, preserve_vectors=v.preserve_vectors,
        export_fmt=v.export_format, color_mode=v.color_mode, icc_mode=v.icc_mode,
        icc_profile_path=v.icc_profile_path, rendering_intent=v.rendering_intent,
        output_plan=plan, overwrite=bool(plan and plan.existing), cleanup_stale=bool(plan and plan.stale),
        cancel_check=cancelled,
    )


def inspect_outputs(outdir, export_jobs, sources, check_cancelled):
    try:
        outdir.mkdir(parents=True, exist_ok=True)
        if not outdir.is_dir():
            raise ValueError(f"Output path is not a folder: {outdir}")
        with tempfile.NamedTemporaryFile(prefix=".artboard-cutter-write-test-", dir=outdir, delete=True):
            pass
    except OSError as exc:
        raise ValueError(f"Output folder is not writable: {outdir}\n{exc}") from exc

    plans = {}
    estimates = []
    profiles = {}
    for job in export_jobs:
        check_cancelled()
        values = job.values
        tiff_image = None
        if values.preserve_vectors and job.source_path.suffix.lower() in {".tif", ".tiff"}:
            _, tiff_image = inspect_lossless_tiff(job.source_path, job.page_index)
        elif values.preserve_vectors and job.source_path.suffix.lower() == ".png":
            tiff_image = inspect_lossless_png(job.source_path, job.page_index)
        paths = build_output_paths(
            outdir,
            validate_output_name(job.output_name),
            values.cuts.count if values.cuts else len(values.widths_mm),
            values.export_format,
            preserve_vectors=values.preserve_vectors,
        )
        plan = OutputPlan.capture(paths, cleanup_stale=True, check_cancelled=check_cancelled)
        if not values.preserve_vectors and values.icc_mode != "Off":
            path = Path(values.icc_profile_path).expanduser().absolute()
            if path not in profiles:
                data, _, _ = read_output_profile(str(path), values.color_mode)
                profiles[path] = (data, values.color_mode)
            data, mode = profiles[path]
            if mode != values.color_mode:
                raise ValueError(f"The selected {mode} profile cannot also be used for {values.color_mode}: {path}")
            plan = replace(plan, icc_profile_bytes=data)
        plans[job.iid] = plan
        try:
            source_size_bytes = job.source_path.stat().st_size
        except OSError:
            source_size_bytes = None
        estimate = estimate_export_job(
            cuts=values.cuts,
            overlap_marks=values.overlap_marks and values.overlap_mark_opacity > 0,
            widths_mm=values.widths_mm,
            height_mm=values.height_mm,
            bleed_mm=values.bleed_mm,
            overlap_mm=values.overlap_mm,
            overlap_mode=values.overlap_mode,
            dpi=values.dpi,
            color_mode=values.color_mode,
            export_format=values.export_format,
            preserve_vectors=values.preserve_vectors,
            output_root=outdir,
            source_size_bytes=source_size_bytes,
            tiff_image=tiff_image,
            icc_size_bytes=len(plan.icc_profile_bytes or b""),
        )
        estimates.append((job.output_name, estimate))
    duplicates = find_duplicate_paths([path for plan in plans.values() for path in plan.final_paths])
    if duplicates:
        raise ValueError(
            f"Two selected jobs would write the same file:\n{duplicates[0]}\n"
            "Rename one of the queue items before exporting."
        )
    protect_sources(plans.values(), sources)
    return plans, estimates


def preflight_summary(outdir, estimates, log):
    total_panels = sum(estimate.panel_count for _name, estimate in estimates)
    total_disk = sum(estimate.estimated_disk_bytes for _name, estimate in estimates)
    warnings = []
    lines = []
    combined_warning = combined_disk_space_warning([estimate for _name, estimate in estimates])
    if combined_warning:
        warnings.append(combined_warning)
        lines.append(f"[PREFLIGHT] {combined_warning}")
    affected = {}
    for name, estimate in estimates:
        lines.append(f"[PREFLIGHT] {name}: " + "; ".join(estimate.summary_lines()))
        for warning in estimate.warnings:
            affected.setdefault(warning, []).append(name)
    # Insert the complete report at once. With a full queue, updating the log
    # widget and its scrollbar for every row blocks the approval dialog.
    log("\n".join(lines))
    for warning, names in affected.items():
        label = names[0] if len(names) == 1 else f"{len(names)} jobs"
        warnings.append(f"{label}: {warning}")
    details = [
        f"Output folder: {outdir.absolute()}",
        f"Jobs: {len(estimates)}   Panels: {total_panels}",
        f"Estimated output space: {format_bytes(total_disk)}",
    ]
    if len(estimates) == 1 and estimates[0][1].assembled_width_note:
        name, estimate = estimates[0]
        details.append(f"{name}: {estimate.assembled_width_note}")
    if warnings:
        details.extend(["", *warnings[:8]])
        if len(warnings) > 8:
            details.append(f"See the Activity Log for {len(warnings) - 8} more warning(s).")
    return "\n".join(details)


@dataclass(frozen=True)
class BatchResult:
    completed: int
    failed: int
    cancelled: bool


def _print_job(job, options, publish):
    """Bound GUI notifications without dropping details or reordering failures."""
    lines = []
    last = monotonic()

    def flush():
        nonlocal last
        if lines:
            publish("log", "\n".join(lines))
            lines.clear()
            last = monotonic()

    def log(text):
        lines.append(str(text))
        if len(lines) >= 32 or monotonic() - last >= .04:
            flush()

    try:
        process_file(job.source_path, options, log_cb=log)
    finally:
        flush()


def run_batch(jobs, plans, directory, cancelled, publish) -> BatchResult:
    """Finish each approved set or roll it back. Keep completed jobs on cancellation."""
    completed = failed = 0

    def interrupt(start):
        for pending in jobs[start:]:
            publish("state", pending.iid, "Interrupted", "pending")
        return BatchResult(completed, failed, True)

    for index, job in enumerate(jobs):
        if cancelled():
            return interrupt(index)
        publish("state", job.iid, "Processing", "valid")
        publish("status", f"Processing {job.output_name} ({index + 1}/{len(jobs)})")
        try:
            options = export_options(job, directory, plans[job.iid], cancelled)
            _print_job(job, options, publish)
        except ExportCancelled:
            publish("state", job.iid, "Cancelled", "pending")
            return interrupt(index + 1)
        except Exception as exc:
            # One codec or publication failure must not discard the rest of the queue.
            _logger.exception("Export failed for %s", job.source_path)
            failed += 1
            publish("state", job.iid, "Error", "error")
            publish("log", f"[ERROR] {job.source_path}: {error_message(exc)}")
        else:
            completed += 1
            publish("state", job.iid, "Done", "valid")
        publish("progress", index + 1)
    return BatchResult(completed, failed, False)
