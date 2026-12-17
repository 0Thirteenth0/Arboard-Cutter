from __future__ import annotations

import logging
import math
from contextlib import ExitStack, contextmanager
from pathlib import Path

try:
    import pymupdf as fitz
except ImportError:
    import fitz  # type: ignore

from .errors import ExportCancelled
from .layout import compute_panel_layout
from .logging_config import log_event
from .lossless_tiff_pdf import export_lossless_image_pdf, inspect_lossless_tiff
from .output_io import OutputPlan, StagedOutputSet, build_output_paths
from .pdf_io import force_page_boxes, page_box_snapshot
from .units import mm_to_pt, pt_to_mm
from .verification import vector_probe_color, verify_pdf_output


def _copy_render_context(source, page_index: int, target) -> None:
    """Preserve page blending, output profiles and layer state on each placement.

    The form copied by show_pdf_page omits the page transparency group and
    document-level color context. Use the page's existing graft map so ICC
    streams and /ON and /OFF references retain their identities, including
    layers with duplicate names. Every intermediate and final PDF has one page.
    """
    mupdf = fitz.mupdf

    def copy_keys(src, dst, keys):
        for key in keys:
            value = mupdf.pdf_dict_gets(src, key)
            if not mupdf.pdf_is_null(value):
                graft = target.Graftmaps[source._graft_id].this
                mupdf.pdf_dict_puts(dst, key, mupdf.pdf_graft_mapped_object(graft, value))

    def catalog(doc):
        return mupdf.pdf_dict_gets(mupdf.pdf_trailer(mupdf.PdfDocument(doc.this)), "Root")

    copy_keys(catalog(source), catalog(target), ("OCProperties", "OutputIntents"))
    src_page = source[page_index]
    dst_page = target[0]
    copy_keys(
        mupdf.pdf_page_from_fz_page(src_page.this).obj(),
        mupdf.pdf_page_from_fz_page(dst_page.this).obj(),
        ("Group", "OutputIntents"),
    )


def _check_printable_links(source, mask) -> None:
    """Reject printable link artwork that would disappear with the action.

    MuPDF's annotation iterators omit links. Read the actual array so direct
    dictionaries without an xref are covered too.
    """
    mupdf = fitz.mupdf
    annotations = mupdf.pdf_dict_gets(source.obj(), "Annots")
    for index in range(mupdf.pdf_array_len(annotations)):
        link = mupdf.pdf_array_get(annotations, index)
        if mupdf.pdf_to_name(mupdf.pdf_dict_gets(link, "Subtype")) != "Link":
            continue
        flags = mupdf.pdf_to_int(mupdf.pdf_dict_gets(link, "F"))
        if flags & mask != fitz.PDF_ANNOT_IS_PRINT:
            continue
        if not mupdf.pdf_is_null(mupdf.pdf_dict_gets(link, "AP")):
            raise ValueError("A link has a custom print appearance.")
        # A border can print even without /AP. /BS supersedes /Border and
        # both default to a one-point line unless a zero width is specified.
        style = mupdf.pdf_dict_gets(link, "BS")
        if mupdf.pdf_is_null(style):
            width = mupdf.pdf_array_get(mupdf.pdf_dict_gets(link, "Border"), 2)
        else:
            width = mupdf.pdf_dict_gets(style, "W")
        if not mupdf.pdf_is_number(width) or mupdf.pdf_to_real(width) != 0:
            raise ValueError("A link has a printable border.")


def _printable_marks(page):
    """Iterate annotations then widgets in MuPDF's paint order."""
    mupdf = fitz.mupdf
    source = mupdf.pdf_page_from_fz_page(page.this)
    # NO_VIEW suppresses screen display only. A print-only mark must survive.
    mask = fitz.PDF_ANNOT_IS_PRINT | fitz.PDF_ANNOT_IS_HIDDEN | fitz.PDF_ANNOT_IS_INVISIBLE
    _check_printable_links(source, mask)
    for first, advance in (
        (mupdf.pdf_first_annot, mupdf.pdf_next_annot),
        (mupdf.pdf_first_widget, mupdf.pdf_next_widget),
    ):
        mark = first(source)
        while mark.m_internal:
            flags = mupdf.pdf_annot_flags(mark)
            if flags & mask == fitz.PDF_ANNOT_IS_PRINT:
                yield mark
            mark = advance(mark)


def _copy_printable_appearances(page, target) -> None:
    """Place only the selected vector appearances on the temporary page.

    show_pdf_page omits annotations. Baking the whole document would include
    screen-only comments and misplace NoRotate marks. Use the original page's
    transform and the same graft map as the page resources and layer catalog.
    """
    mupdf = fitz.mupdf
    source = page.parent
    graft = target.Graftmaps[source._graft_id].this
    output = target[0]
    dest_page = mupdf.pdf_page_from_fz_page(output.this)
    resources = mupdf.pdf_page_resources(dest_page)
    if mupdf.pdf_is_null(resources):
        resources = mupdf.pdf_dict_puts_dict(dest_page.obj(), "Resources", 2)
    if not mupdf.pdf_is_dict(resources):
        raise ValueError("The page has invalid resources.")

    def add_resource(group, obj):
        entries = mupdf.pdf_dict_gets(resources, group)
        if mupdf.pdf_is_null(entries):
            entries = mupdf.pdf_dict_puts_dict(resources, group, 1)
        if not mupdf.pdf_is_dict(entries):
            raise ValueError(f"Invalid {group} resources.")
        index = mupdf.pdf_dict_len(entries)
        while not mupdf.pdf_is_null(mupdf.pdf_dict_gets(entries, f"Print{index}")):
            index += 1
        name = f"Print{index}"
        mupdf.pdf_dict_puts(entries, name, mupdf.pdf_graft_mapped_object(graft, obj))
        return name

    needs_appearances = source.xref_get_key(source.pdf_catalog(), "AcroForm/NeedAppearances") == ("bool", "true")
    commands = []
    for mark in _printable_marks(page):
        if needs_appearances and mupdf.pdf_annot_type(mark) == fitz.PDF_ANNOT_WIDGET:
            raise ValueError("The form requests regenerated appearances.")
        # pdf_annot_ap resolves the active /AS state, including check boxes.
        appearance = mupdf.pdf_annot_ap(mark)
        if (
            not mupdf.pdf_is_stream(appearance)
            or mupdf.pdf_to_name(mupdf.pdf_dict_gets(appearance, "Subtype")) != "Form"
        ):
            raise ValueError("A stored normal appearance is missing or unsupported.")
        matrix = mupdf.pdf_annot_transform(mark)
        values = (matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f)
        if not all(map(math.isfinite, values)) or matrix.a * matrix.d == matrix.b * matrix.c:
            raise ValueError("The appearance has an invalid placement.")
        layer = mupdf.pdf_dict_gets(mupdf.pdf_annot_obj(mark), "OC")
        if not mupdf.pdf_is_null(layer):
            commands.append(f"/OC /{add_resource('Properties', layer)} BDC")
        name = add_resource("XObject", appearance)
        commands.append(f"q {fitz.format_g(values)} cm /{name} Do Q")
        if not mupdf.pdf_is_null(layer):
            commands.append("EMC")
    if commands:
        # Reset graphics state before the marks even if the artwork left a
        # transformation or clipping path in effect.
        output.wrap_contents()
        fitz.TOOLS._insert_contents(output, b"q\n", overlay=False)
        overlay = "\nQ\n" + "\n".join(commands) + "\n"
        fitz.TOOLS._insert_contents(output, overlay.encode("ascii"), overlay=True)


@contextmanager
def _print_layers(doc):
    """Apply Print events to MuPDF's transient layer state, never the catalog.

    Print usage alone suppresses disabled groups before checking PrintState.
    Resolve each rule by object reference since duplicate layer names are legal.
    """
    mupdf = fitz.mupdf
    pdf = mupdf.PdfDocument(doc.this)
    get = mupdf.pdf_dict_gets
    catalog = get(mupdf.pdf_trailer(pdf), "Root")
    properties = get(catalog, "OCProperties")
    rules = get(get(properties, "D"), "AS")
    groups = get(properties, "OCGs")

    def items(array):
        return (mupdf.pdf_array_get(array, i) for i in range(mupdf.pdf_array_len(array)))

    error = "Unsupported PDF print layer rule. Flatten the intended print appearance in a copy before exporting."
    targets = set()
    for rule in items(rules):
        if mupdf.pdf_to_name(get(rule, "Event")) != "Print":
            continue
        if {mupdf.pdf_to_name(category) for category in items(get(rule, "Category"))} != {"Print"}:
            raise ValueError(error)
        selected = get(rule, "OCGs")
        if mupdf.pdf_is_null(selected):
            selected = groups
        if not mupdf.pdf_is_array(selected):
            raise ValueError(error)
        targets.update(mupdf.pdf_to_num(group) for group in items(selected))

    changes = {}
    expected = []
    if targets:
        if 0 in targets or mupdf.pdf_count_layers(pdf) != mupdf.pdf_array_len(groups):
            raise ValueError(error)
        # MuPDF 1.28.2 indexes layers by descending object number, independent
        # of catalog or UI order. Verify the result by reference before paint.
        layers = sorted(items(groups), key=mupdf.pdf_to_num, reverse=True)
        for index, group in enumerate(layers):
            ref = mupdf.pdf_to_num(group)
            if ref not in targets:
                continue
            targets.remove(ref)
            state = get(get(get(group, "Usage"), "Print"), "PrintState")
            if mupdf.pdf_is_null(state):
                continue
            value = mupdf.pdf_to_name(state)
            if value not in {"ON", "OFF"}:
                raise ValueError(error)
            expected.append((group, value == "OFF"))
            enabled = mupdf.pdf_layer_is_enabled(pdf, index)
            if enabled != (value == "ON"):
                changes[index] = enabled
        if targets:
            raise ValueError(error)

    try:
        for index, previous in changes.items():
            mupdf.pdf_enable_layer(pdf, index, not previous)
        for group, hidden in expected:
            if mupdf.pdf_is_ocg_hidden(pdf, mupdf.PdfResourceStack(), "Print", group) != hidden:
                raise ValueError(error)
        yield
    finally:
        for index, previous in changes.items():
            mupdf.pdf_enable_layer(pdf, index, previous)


def print_pixmap(page, **kwargs):
    """Render the prepared page using the PDF's print layer configuration.

    Page.get_pixmap builds its display list for screen viewing. Build that
    list with Print usage when optional content is present. The display
    list still accepts the caller's exact panel matrix and bounded clip.
    """
    doc = getattr(page, "parent", None)
    if not getattr(doc, "is_pdf", False) or doc.xref_get_key(doc.pdf_catalog(), "OCProperties")[0] == "null":
        return page.get_pixmap(**kwargs)
    mupdf = fitz.mupdf
    source = mupdf.pdf_page_from_fz_page(page.this)
    commands = fitz.DisplayList(mupdf.fz_bound_page(page.this))
    device = mupdf.fz_new_list_device(commands.this)
    try:
        with _print_layers(doc):
            mupdf.pdf_run_page_with_usage(source, device, mupdf.FzMatrix(), "Print", mupdf.FzCookie())
    finally:
        mupdf.fz_close_device(device)
    return commands.get_pixmap(**kwargs)


@contextmanager
def printable_page(doc, page_index: int, *, unrotate: bool = False):
    """Share one print appearance policy between preview, raster and vector output.

    Rasterization uses the page rotation. Vector placement rotates the content
    explicitly, so only that path needs an unrotated source. Never modify the
    original document or copy unannotated pages unnecessarily.
    """
    if not getattr(doc, "is_pdf", False):
        yield doc, page_index
        return
    page = doc.load_page(page_index)
    annotated = doc.xref_get_key(page.xref, "Annots")[0] != "null"
    if not annotated and not (unrotate and page.rotation):
        yield doc, page_index
        return
    with fitz.open() as prepared:
        prepared.insert_pdf(
            doc,
            from_page=page_index,
            to_page=page_index,
            rotate=0 if unrotate else page.rotation,
            links=False,
            annots=False,
            widgets=False,
            final=0,  # Keep the graft map for layers and printable appearances.
        )
        _copy_render_context(doc, page_index, prepared)
        if annotated:
            try:
                _copy_printable_appearances(page, prepared)
            except Exception as exc:
                raise RuntimeError(
                    f"Cannot preserve printable annotations or form fields on page {page_index + 1}. "
                    f"Flatten printable appearances in a copy of the PDF and retry. {exc}"
                ) from exc
        yield prepared, 0


def _to_source(visible_rect, unrotated_rect, rotation):
    """Map visible physical bounds back to the source, including /UserUnit."""
    undo_rotation = fitz.Matrix(-rotation)
    return undo_rotation * (visible_rect * undo_rotation).torect(unrotated_rect)


def _verify_panel(path, name, size_pt, source, clip, log_cb, rotation=0) -> None:
    result = verify_pdf_output(path, expected_size_pt=size_pt, vector_probe=True)
    if result.uniform:
        # A solid panel is valid if the entire source crop has that color.
        # The source was unrotated for placement in all modes.
        source_size = size_pt[::-1] if rotation % 180 else size_pt
        expected = vector_probe_color(source, clip, source_size)
        if expected is None or expected != result.uniform_rgb:
            raise RuntimeError(
                f"Output verification failed for {name}: blank/uniform output does not match the source crop."
            )
    if log_cb:
        log_cb(f"[VERIFY] {result.summary}")


def export_artboards_vector_uniform(
    src_doc,
    widths_mm,
    height_mm,
    bleed_mm,
    overlap_mm,
    overlap_mode,
    base_name,
    outdir: Path,
    fit_mode: str = "stretch",
    page_index: int = 0,
    log_cb=None,
    structured_logger: logging.Logger | None = None,
    overwrite: bool = False,
    cleanup_stale: bool = False,
    cancel_check=None,
    verify_outputs: bool = True,
    output_plan: OutputPlan | None = None,
):
    fit_mode = str(fit_mode or "stretch").strip().lower()
    if fit_mode not in {"stretch", "width", "height"}:
        raise ValueError(f"Unsupported PDF Preserve fit mode: {fit_mode}")
    with ExitStack() as temporary_docs:
        working_doc = src_doc
        if not getattr(src_doc, "is_pdf", True):
            # Match the native path in process_file before convert_to_pdf
            # silently reduces depth or changes transparent colors.
            path = getattr(src_doc, "name", None)
            suffix = Path(path).suffix.lower() if path else ""
            if suffix == ".png" or (
                suffix in {".tif", ".tiff"} and inspect_lossless_tiff(Path(path), page_index)[1] is not None
            ):
                return export_lossless_image_pdf(
                    Path(path), page_index=page_index, widths_mm=widths_mm, height_mm=height_mm,
                    bleed_mm=bleed_mm, overlap_mm=overlap_mm, overlap_mode=overlap_mode,
                    base_name=base_name, outdir=outdir, fit_mode=fit_mode, overwrite=overwrite,
                    cleanup_stale=cleanup_stale, cancel_check=cancel_check, verify_outputs=verify_outputs,
                    log_cb=log_cb, output_plan=output_plan,
                )
            stream = getattr(src_doc, "stream", None)
            if stream and stream[:8] == b"\x89PNG\r\n\x1a\n":
                raise ValueError("Open the original PNG file by path to preserve its samples in Lossless PDF.")
            if stream and stream[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
                raise ValueError("Open the original TIFF file by path to preserve its samples in Lossless PDF.")
            working_doc = temporary_docs.enter_context(fitz.open("pdf", src_doc.convert_to_pdf()))

        page = working_doc.load_page(page_index)
        src_rect = page.rect
        rotation = page.rotation

        bleed_eff = max(0.0, float(bleed_mm))
        panel_layout, target_w_mm, overlap_mm = compute_panel_layout(widths_mm, bleed_eff, overlap_mm, overlap_mode)
        target_h_mm = height_mm + 2 * bleed_eff
        target_w_pt = mm_to_pt(target_w_mm)
        target_h_pt_requested = mm_to_pt(target_h_mm)
        final_paths = build_output_paths(outdir, base_name, len(panel_layout), "pdf", preserve_vectors=True)

        if fit_mode == "stretch":
            sx = (target_w_pt / float(src_rect.width)) if src_rect.width else 1.0
            sy = (target_h_pt_requested / float(src_rect.height)) if src_rect.height else 1.0
            target_h_pt = target_h_pt_requested
            scale_log = [sx, sy]
        elif fit_mode == "width":
            scale = (target_w_pt / float(src_rect.width)) if src_rect.width else 1.0
            target_h_pt = scale * float(src_rect.height)
            sx = scale
            sy = scale
            scale_log = scale
        else:
            target_h_pt = target_h_pt_requested
            scale = (target_h_pt / float(src_rect.height)) if src_rect.height else 1.0
            sx = scale
            sy = scale
            scale_log = scale

        log_event(
            structured_logger,
            logging.INFO,
            "vector_export_start",
            base_name=base_name,
            fit_mode=fit_mode,
            overlap_mode=overlap_mode,
            source_is_pdf=bool(getattr(src_doc, "is_pdf", True)),
            target_width_mm=target_w_mm,
            target_height_mm=pt_to_mm(target_h_pt),
            scale_factor=scale_log,
            page_boxes=page_box_snapshot(page),
        )

        working_doc, page_index = temporary_docs.enter_context(
            printable_page(working_doc, page_index, unrotate=True)
        )

        if fit_mode == "stretch":
            _export_artboards_vector_stretch_from_master(
                src_doc=working_doc,
                page_index=page_index,
                src_rect=src_rect,
                panel_layout=panel_layout,
                target_w_pt=target_w_pt,
                target_h_pt=target_h_pt,
                target_w_mm=target_w_mm,
                target_h_mm=target_h_mm,
                base_name=base_name,
                outdir=outdir,
                sx=sx,
                sy=sy,
                log_cb=log_cb,
                structured_logger=structured_logger,
                final_paths=final_paths,
                overwrite=overwrite,
                cleanup_stale=cleanup_stale,
                cancel_check=cancel_check,
                verify_outputs=verify_outputs,
                rotation=rotation,
                output_plan=output_plan,
            )
            return final_paths

        to_source = _to_source(src_rect, working_doc[page_index].rect, rotation)
        with StagedOutputSet(
            final_paths, overwrite=overwrite, cleanup_stale=cleanup_stale, plan=output_plan
        ) as outputs:
            for idx, panel in enumerate(panel_layout):
                if cancel_check and cancel_check():
                    raise ExportCancelled("Export cancelled.")
                left_mm = panel.outer_left
                right_mm = panel.outer_right
                x0_t = mm_to_pt(left_mm)
                x1_t = mm_to_pt(right_mm)
                w_t = x1_t - x0_t
                h_t = target_h_pt

                clip_src = (
                    fitz.Rect(
                        src_rect.x0 + x0_t / sx,
                        src_rect.y0,
                        src_rect.x0 + x1_t / sx,
                        src_rect.y0 + target_h_pt / sy,
                    )
                    * to_source
                )

                log_event(
                    structured_logger,
                    logging.INFO,
                    "vector_compute_crop",
                    panel=idx + 1,
                    crop_rect_mm=[left_mm, 0.0, right_mm, pt_to_mm(h_t)],
                    source_clip_pt=[clip_src.x0, clip_src.y0, clip_src.x1, clip_src.y1],
                    output_size_pt=[w_t, h_t],
                    scale_factor=scale_log,
                )

                out = fitz.open()
                try:
                    out_page = out.new_page(width=w_t, height=h_t)
                    force_page_boxes(out_page)
                    out_page.show_pdf_page(
                        out_page.rect, working_doc, page_index, clip=clip_src, rotate=-rotation, keep_proportion=True
                    )
                    _copy_render_context(working_doc, page_index, out)
                    out_name = final_paths[idx].name
                    out.save(outputs.stage_paths[idx])
                finally:
                    out.close()

                if verify_outputs:
                    _verify_panel(
                        outputs.stage_paths[idx], out_name, (w_t, h_t), working_doc[page_index], clip_src, log_cb, rotation
                    )

                if log_cb:
                    log_cb(
                        f"[CROP] {out_name} (PDF PRESERVE {fit_mode.upper()}): x=[{pt_to_mm(x0_t):.3f},{pt_to_mm(x1_t):.3f}] mm  "
                        f"w={pt_to_mm(w_t):.3f} mm  h={pt_to_mm(h_t):.3f} mm  scale={sx:.6f}"
                    )
            if cancel_check and cancel_check():
                raise ExportCancelled("Export cancelled.")
            outputs.commit(cancel_check=cancel_check)
        return final_paths


def _export_artboards_vector_stretch_from_master(
    src_doc,
    page_index: int,
    src_rect,
    panel_layout,
    target_w_pt: float,
    target_h_pt: float,
    target_w_mm: float,
    target_h_mm: float,
    base_name: str,
    outdir: Path,
    sx: float,
    sy: float,
    log_cb=None,
    structured_logger: logging.Logger | None = None,
    final_paths: list[Path] | None = None,
    overwrite: bool = False,
    cleanup_stale: bool = False,
    cancel_check=None,
    verify_outputs: bool = True,
    rotation: int = 0,
    output_plan: OutputPlan | None = None,
) -> None:
    """
    Vector stretch pipeline:
    1. Place the whole source page onto a full-size target master page with
       keep_proportion=False, applying the global X/Y stretch once.
    2. Clip each panel from that stretched master coordinate space.

    This mirrors the raster mental model: resize the whole artwork first, then
    dissect it into artboards.
    """
    final_paths = final_paths or build_output_paths(outdir, base_name, len(panel_layout), "pdf", preserve_vectors=True)
    master = fitz.open()
    try:
        master_page = master.new_page(width=target_w_pt, height=target_h_pt)
        force_page_boxes(master_page)
        master_page.show_pdf_page(master_page.rect, src_doc, page_index, rotate=-rotation, keep_proportion=False)
        _copy_render_context(src_doc, page_index, master)
        if verify_outputs:
            # Compare with the prepared source, so a failed first placement
            # cannot become the reference for every subsequent panel.
            source_page = src_doc[page_index]
            target = fitz.Rect(0, 0, target_w_pt, target_h_pt)
            to_source = _to_source(target, source_page.rect, rotation)

        log_event(
            structured_logger,
            logging.INFO,
            "vector_stretch_master_created",
            target_size_mm=[target_w_mm, target_h_mm],
            target_size_pt=[target_w_pt, target_h_pt],
            scale_factor=[sx, sy],
            source_clip_pt=[src_rect.x0, src_rect.y0, src_rect.x1, src_rect.y1],
        )

        with StagedOutputSet(
            final_paths, overwrite=overwrite, cleanup_stale=cleanup_stale, plan=output_plan
        ) as outputs:
            for idx, panel in enumerate(panel_layout):
                if cancel_check and cancel_check():
                    raise ExportCancelled("Export cancelled.")
                left_mm = panel.outer_left
                right_mm = panel.outer_right
                x0_t = mm_to_pt(left_mm)
                x1_t = mm_to_pt(right_mm)
                w_t = x1_t - x0_t
                h_t = target_h_pt
                master_clip = fitz.Rect(x0_t, 0.0, x1_t, target_h_pt)

                log_event(
                    structured_logger,
                    logging.INFO,
                    "vector_stretch_panel_clip",
                    panel=idx + 1,
                    crop_rect_mm=[left_mm, 0.0, right_mm, target_h_mm],
                    master_clip_pt=[master_clip.x0, master_clip.y0, master_clip.x1, master_clip.y1],
                    output_size_pt=[w_t, h_t],
                    scale_factor=[sx, sy],
                )

                out = fitz.open()
                try:
                    out_page = out.new_page(width=w_t, height=h_t)
                    force_page_boxes(out_page)
                    out_page.show_pdf_page(out_page.rect, master, 0, clip=master_clip, keep_proportion=False)
                    _copy_render_context(master, 0, out)
                    out_name = final_paths[idx].name
                    out.save(outputs.stage_paths[idx])
                finally:
                    out.close()

                if verify_outputs:
                    _verify_panel(
                        outputs.stage_paths[idx], out_name, (w_t, h_t), source_page,
                        master_clip * to_source, log_cb, rotation,
                    )

                if log_cb:
                    log_cb(
                        f"[CROP] {out_name} (PDF PRESERVE STRETCH): x=[{pt_to_mm(x0_t):.3f},{pt_to_mm(x1_t):.3f}] mm  "
                        f"w={pt_to_mm(w_t):.3f} mm  h={pt_to_mm(h_t):.3f} mm  sx={sx:.6f} sy={sy:.6f}"
                    )
            if cancel_check and cancel_check():
                raise ExportCancelled("Export cancelled.")
            outputs.commit(cancel_check=cancel_check)
    finally:
        master.close()
