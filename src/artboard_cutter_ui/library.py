"""Import scheduling and active-page lifetime for the Qt workspace."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from threading import Event

from PySide6.QtWidgets import QFileDialog, QInputDialog

from src.artboard_cutter_core.errors import error_message
from src.artboard_cutter_core.illustrator_integration import (
    get_illustrator_artboard_names,
)
from src.artboard_cutter_core.jobs import is_job_file_path
from src.artboard_cutter_core.profiles import (
    ArtworkProfile,
    create_artwork_profiles,
    make_unique_output_names,
    sanitize_output_name,
)
from src.artboard_cutter_core.source_state import SourcePage, source_stamp

from .backend import SAMPLE_PATH, load_document, sample_source
from .canvas import preview_image
from .editor import History, measurements
from .previews import PreviewCache
from .render_process import large_source
from .session import defaults

EXTENSIONS = {".pdf", ".ai", ".tif", ".tiff", ".jpg", ".jpeg", ".png"}


@dataclass
class Removal:
    """Removed artboards, and what undo needs to bring them back."""
    rows: list
    order: list
    history: dict
    totals: dict
    job: tuple
    places: dict  # where every artboard was on the canvas
    marks: dict  # the layout every artboard had, to tell older changes from newer ones


class ArtworkActions:
    artwork_folder = None  # where the file dialog starts, when a booth is open in Boothworks

    def setup_library(self):
        self.profiles = self.tree.profiles
        self.active = self.profile = None
        self.history, self.invalid_totals, self.names_pending = {}, {}, {}
        self.removed, self.restored = [], []  # removals to undo and to redo
        self._staying = False  # a removal, or undoing it, leaves the view where it is
        self.list_mode = False
        self.import_epoch = 0
        self.imports, self.deferred_imports = deque(), []
        self.import_active = False
        self.select_after_imports = False
        self.current_preview = self.next_preview = self.deferred_preview = None
        self.canvas.cache = PreviewCache(self)
        self.canvas.boardPicked.connect(self.pick_board)
        self.canvas.boardsSelected.connect(self.pick_boards)
        self.canvas.boardsMoved.connect(self.schedule_recovery)
        self.tree.activatedRow.connect(self.switch)
        self.tree.edits.connect(self.queue_edited)
        self.tree.renameRequested.connect(self.rename)
        self.tree.namesRequested.connect(self.fetch_names)

    def pick_board(self, key):
        if key in self.profiles:
            self.canvas.piece_picked = False
            self.pick_boards({key})

    def select_all_boards(self):
        if self.busy:
            return
        if self.pending:
            self.select_after_imports = True
            self._status("Selecting all artboards when imports finish…")
            self._enable()
        elif self.profiles:
            self.pick_boards(self.profiles.keys())

    def pick_boards(self, keys):
        if self.busy:
            return
        if self.select_after_imports:
            self.select_after_imports = False
            self._enable()
            self._restore_status()
        if self.canvas._board_press:
            self.canvas._end_drag()
        if keys and self.active not in keys:
            # Only one detail preview is needed, even when the box spans the entire queue.
            primary = next((key for key in self.profiles if key in keys), None)
            if primary is None:
                return
            self.tree.select_key(primary)
        self.tree.replace_checked(keys)
        self.tree.highlight_keys(self.tree.checked)
        self.show_inspector(len(self.tree.checked) == 1)

    def open_file(self):
        if self.busy:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self, "Add artwork", str(self.artwork_folder or self.session.settings.last_input_path),
            "Artwork (*.pdf *.ai *.tif *.tiff *.jpg *.jpeg *.png);;All files (*.*)",
        )
        if files:
            self.add_files(files)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if not self.busy and urls and all(url.isLocalFile() for url in urls):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if self.busy:
            return
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if len(paths) == 1 and is_job_file_path(paths[0]):
            self.load_job_path(paths[0])
        elif paths:
            self.add_files(paths)
        event.acceptProposedAction()

    def add_files(self, paths, *, sample=False):
        if self.busy:
            return
        values = defaults(self.profile or self.session.settings)
        for name in paths:
            path = Path(name).expanduser().absolute()
            use_sample = sample and path == SAMPLE_PATH
            if use_sample:
                try:
                    path = sample_source()
                except (OSError, ValueError) as exc:
                    self.warn("Could not open sample", str(exc))
                    continue
            if path.suffix.lower() not in EXTENSIONS:
                self.log(f"[WARN] Unsupported artwork: {path}")
                self._status(f"Unsupported file: {path.name}", warning=True, temporary=True)
                continue
            if path in self.tree.groups:
                self.tree.select_key(self.tree.children(self.tree.groups[path])[0])
                continue
            if path not in self.pending:
                self.pending.add(path)
                self.imports.append((self.import_epoch, path, values, use_sample))
        self.drawer.update_count()
        self._import_next()

    def _import_next(self):
        if self.import_active or not self.imports or self.busy:
            return
        # Give the first artwork priority. For large drops, batch later rows
        # so the queue and the entire scene are laid out once per group.
        size = min(12, len(self.imports)) if self.active and len(self.pending) >= 12 else 1
        batch = [self.imports.popleft() for _ in range(size)]
        epoch, path, _, _ = batch[0]
        self.import_active = True
        self._status(f"Reading {path.name}   ·   {len(self.pending)} remaining")
        self._enable()

        def probe(path, values, sample):
            actual = path.resolve(strict=True)
            if sample:
                return [load_document(actual, sample_layout=True).profile]
            if large_source(actual):
                return self.workers.renderer.call("import", actual, values)
            return create_artwork_profiles(actual, **values)

        def read():
            results = []
            for _, source, values, sample in batch:
                try:
                    profiles = probe(source, values, sample)
                except Exception as exc:  # noqa: BLE001 - report each decoder error on its own row
                    results.append((source, values, None, exc))
                else:
                    results.append((source, values, profiles, None))
            return results

        def finished(results, error):
            self.import_active = False
            if epoch == self.import_epoch:
                if error:
                    results = [(p, values, None, error) for _, p, values, _ in batch]
                if self._exporting or self.job_busy:
                    self.deferred_imports.extend(results)
                elif not self._closing or self._keep_snapshot:
                    self._add_imports(results)
            self._import_next()

        self.workers.start(read, finished)

    def _add_imports(self, results):
        profiles = []
        for path, values, pages, error in results:
            self.pending.discard(path)
            if not error:
                profiles.extend(pages)
                continue
            self.log(f"[WARN] Cannot probe {path}: {error_message(error)}")
            failed = ArtworkProfile(file_path=str(path), output_name=sanitize_output_name(path.stem, "Artwork"),
                                    output_status="Probe failed", validation_state="error",
                                    raster_export_format=values["export_format"], **values)
            failed.apply_export_mode_rules()
            profiles.append(failed)
        added = self.tree.append(profiles)
        if added:
            self.log("\n".join(f"[INFO] {p.file_name}    {p.original_size_label()}" for p in profiles))
            if not self._closing:
                if not self.active:
                    self.tree.select_key(added[0])
                self.drawer.auto_open()
            self._enable()
        if not self.pending and self.select_after_imports and not self._closing:
            self.select_after_imports = False
            self.select_all_boards()
            self._enable()
        if not self.pending and self.save_after_imports and not self._closing:
            save, self.save_after_imports = self.save_after_imports, None
            save()
            if self._close_after_save and not self._saving:
                # The user cancelled the deferred picker or validation failed.
                self._close_after_save = self._keep_snapshot = False

    def flush_imports(self):
        results, self.deferred_imports = self.deferred_imports, []
        if results:
            self._add_imports(results)
        self._import_next()

    def queue_edited(self):
        rows_changed = self.canvas.scene.boards.keys() != self.profiles.keys()
        if rows_changed:
            canvas, before = self.canvas, self.canvas.scene.boards
            canvas._end_drag()
            canvas._stop_motion()
            with canvas.still():
                canvas.scene.sync(self.profiles)
                canvas.cache.sync()
            if not self._staying and self.profiles:  # files were added
                if before and canvas.isVisible():
                    canvas.reveal([k for k in self.profiles if k not in before])
                else:
                    canvas.fit()
        # The saved export flags also drive the blue outlines. A queue row
        # can still receive keyboard focus without changing the print set.
        if self.canvas.selected_boards != self.tree.checked:
            if not rows_changed:
                self.select_after_imports = False
            if self.canvas._board_press:
                self.canvas._end_drag()
            self.canvas.selected_boards = frozenset(self.tree.checked)
            self._selection_format()
            if len(self.tree.checked) != 1 or self.active not in self.tree.checked:
                self.show_inspector(False)
        self.canvas.update()
        self.drawer.update_count()
        if self.active in self.profiles:
            self._title()
            if not self.pending:
                self._restore_status()
        self.schedule_recovery()
        self._enable()

    def clear(self):
        if not self.busy and self.confirm("Clear queue?", "Remove all artwork and pending imports from the queue?"):
            self.replace_queue([])

    def replace_queue(self, profiles):
        self.import_epoch += 1
        self.pending.clear()
        self.imports.clear()
        self.deferred_imports.clear()
        self.names_pending.clear()
        self.save_after_imports = None
        self._close_after_save = False
        self.select_after_imports = False
        self._set_job_revision(None)
        self._clear_active()
        self.history.clear()
        self.removed.clear()
        self.restored.clear()
        self.batches.clear()
        self.invalid_totals.clear()
        self.tree.reset_queue()
        if profiles:
            added = self.tree.append(profiles)
            self.tree.select_key(added[0])
            self.drawer.auto_open()
        else:
            self.workers.release_renderer()
        self._enable()

    def _clear_active(self):
        self._cancel_preview()
        self.show_inspector(False)
        self.active = self.profile = None
        self.canvas.scene.active = None
        self._valid = False
        self.canvas.clear_image("")
        self.name.set_value("Artwork preview")
        self.dimensions.set_value("")
        self.navigation.hide()
        self._restore_status()

    def delete_selected(self):
        """The Delete key: a chosen piece of a Manual layout, highlighted rows of the file list, or the
        artboards with a blue outline."""
        canvas, pieces = self.canvas, self.piece_editor
        if self.busy or canvas.editing_gesture:
            return
        cuts = self.profile.cuts if self.profile else None
        if cuts and not cuts.screen and canvas.inspector_open and (canvas.piece_picked or pieces.tree.hasFocus()):
            if pieces.remove.isEnabled():
                pieces.remove.click()
            else:
                self._status("This is the only piece. Click the artboard's name to delete the artboard.", True, temporary=True)
        elif self.tree.hasFocus():
            self.remove_selected()
        elif canvas.selected_boards:
            self.remove_artboards(canvas.selected_boards)
        elif self.profiles:
            self._status("Select an artboard to delete.", True, temporary=True)

    def remove_selected(self):
        self.remove_artboards(self.tree.selected_keys())

    def remove_artboards(self, keys):
        keys = [k for k in self.profiles if k in keys]
        if self.busy or not keys:
            return
        self.restored.clear()
        self._staying = True
        try:
            self.removed.append(self._remove(keys))
        finally:
            self._staying = False
        self.removed = self.removed[-60:]
        self._enable()
        rows = self.removed[-1].rows
        name = rows[0][1].file_name if len(rows) == 1 else f"{len(rows)} artboards"
        self._status(f"Removed {name}. Ctrl+Z brings {'it' if len(rows) == 1 else 'them'} back.", temporary=True)

    def _marks(self):
        return {key: state.committed for key, state in self.history.items()}

    def _removal_next(self, direction):
        """Whether undo (-1) or redo (1) is about a removal, not about the layout of the active artboard."""
        steps = self.removed if direction < 0 else self.restored
        state = self.history.get(self.active)
        if not steps or state is None:
            return bool(steps)
        newer = state.undo if direction < 0 else state.redo
        if self.active not in steps[-1].marks:
            return not newer
        return not any(layout is steps[-1].marks[self.active] for layout in newer)

    def _step_removal(self, direction):
        self._staying = True
        try:
            self._undo_removal(direction)
        finally:
            self._staying = False

    def _undo_removal(self, direction):
        if direction > 0:
            keys = [k for k, *_ in self.restored.pop().rows if k in self.profiles]
            if keys:
                self.removed.append(self._remove(keys))
        else:
            step = self.removed.pop()
            empty = not self.profiles
            self.history.update(step.history)
            self.invalid_totals.update(step.totals)
            # The canvas centers what is left, so what comes back has to move along with it.
            for key, place in step.places.items():
                if key in self.profiles and place:
                    now = self.profiles[key].canvas_position
                    for _, p, _ in step.rows:
                        if p.canvas_position:
                            p.canvas_position = now and tuple(
                                v + n - o for v, n, o in zip(p.canvas_position, now, place, strict=True))
                    break
            keys = self.tree.restore(step.rows, step.order)
            for key in step.history.keys() - self.profiles.keys():
                self.history.pop(key)
                self.invalid_totals.pop(key, None)
            if keys:
                if empty:
                    self._set_job_revision(*step.job)
                self.tree.select_key(keys[0])
                self.tree.highlight_keys(self.tree.checked | {keys[0]})
                step.marks = self._marks()
                self.restored.append(step)
            else:
                self._status("Those files were added again already.", temporary=True)
        self._enable()

    def _remove(self, keys):
        order = list(self.profiles)
        step = Removal([], order, {k: self.history[k] for k in keys if k in self.history},
                       {k: self.invalid_totals[k] for k in keys if k in self.invalid_totals},
                       (self.job_revision, self._saved_state),
                       {k: p.canvas_position for k, p in self.profiles.items()}, self._marks())
        next_index = order.index(keys[0])
        if self.active in keys:
            self._clear_active()
        step.rows = self.tree.take(keys)
        for key in keys:
            self.history.pop(key, None)
            self.invalid_totals.pop(key, None)
        if self.profiles:
            target = self.active or list(self.profiles)[min(next_index, len(self.profiles)-1)]
            self.tree.select_key(target)
            self.switch(target)
            self._title()
        else:
            self._set_job_revision(None)
            if not self.pending:
                self.workers.release_renderer()
        return step

    def rename(self, key):
        if self.busy or key not in self.profiles:
            return
        name = self.profiles[key].file_name
        while not self.busy and key in self.profiles:
            name, accepted = QInputDialog.getText(
                self, "Rename artwork", "Output filename without extension", text=name)
            if not accepted:
                return
            try:
                self.tree.rename(key, name)
                return
            except ValueError as exc:
                self.warn("Invalid output name", str(exc))

    def fetch_names(self, key=None):
        if self.busy:
            return
        key = key or self.active
        if not key:
            return
        path = Path(self.profiles[key].file_path)
        if path.suffix.lower() != ".ai":
            self._status("Illustrator names are available for AI files.", True, temporary=True)
            return
        requested = {k: self.profiles[k].file_name for k in self.tree.siblings(key)}
        self.names_pending[path] = requested
        self._status(f"Reading names from Illustrator for {path.name}…")

        def finished(names, error):
            if self.names_pending.get(path) is not requested:
                return
            self.names_pending.pop(path)
            if self.busy or path not in self.tree.groups:
                return
            if not names:
                self.warn("Artboard names unavailable",
                          "Open Illustrator and close any prompts, then try again. Current names have been kept.")
                return
            editable, reserved, candidates = [], [], []
            for child in self.tree.children(self.tree.groups[path]):
                p = self.profiles[child]
                if p.file_name != requested.get(child):
                    reserved.append(p.file_name)
                    continue
                i = p.source_page_index
                fallback = f"{path.stem}{i+1}" if p.source_page_count > 1 else path.stem
                candidates.append(sanitize_output_name(names[i] if i < len(names) else fallback, fallback))
                editable.append(child)
            unique = make_unique_output_names(reserved + candidates)[len(reserved):]
            for child, name in zip(editable, unique, strict=True):
                self.tree.rename(child, name)
            self._status(f"Read Illustrator names for {path.name}.", temporary=True)

        operation = partial(get_illustrator_artboard_names, path, timeout_seconds=20, require_running=True)
        self.workers.start(operation, finished)

    def change_page(self, delta):
        if self.active:
            keys = self.tree.siblings(self.active)
            index = keys.index(self.active) + delta
            if 0 <= index < len(keys):
                self.tree.select_key(keys[index])

    def _title(self):
        p = self.profile
        self.canvas.scene.active = self.active
        self.inspector.set_title(p.file_name)
        count = len(self.canvas.selected_boards)
        if count > 1 and self.active in self.canvas.selected_boards and not self.canvas.inspector_open:
            self.name.set_value(f"{count} artboards selected")
            self.selection_hint.setText("Drag to move   ·   Esc to clear")
        else:
            self.selection_hint.setText("Shift to add   ·   Ctrl+A for all" if self.canvas.scene.multi
                                        else "Click artwork to edit")
            self.name.set_value(p.file_name if p.file_name != Path(p.file_path).stem else p.source_file_name)
        keys = self.tree.siblings(self.active)
        self.navigation.setVisible(p.source_page_count > 1)
        self.page_label.setText(f"{p.source_page_index+1} / {p.source_page_count}")
        self.previous.setEnabled(len(keys) > 1 and keys[0] != self.active)
        self.next.setEnabled(len(keys) > 1 and keys[-1] != self.active)

    def set_document(self, doc):
        """Open a pre-rendered proof in the actual queue, e.g. for packaged diagnostics."""
        self.replace_queue([])
        key, = self.tree.append([replace(doc.profile)])
        self.active, self.profile = key, self.profiles[key]
        self.history[key] = History(measurements(self.profile))
        self.tree.select_key(key)
        self._title()
        self.canvas.set_image(preview_image(doc.image))
        self._sync()

    def switch(self, key):
        if self._closing or self.active == key or key not in self.profiles:
            return
        self._commit()
        self.show_inspector(False)
        self.active, self.profile = key, self.profiles[key]
        self.history.setdefault(key, History(measurements(self.profile)))
        self._title()
        self.preview(key)
        self._sync()
        if self.canvas.scene.multi and not self._staying and key not in self.canvas.scene.visible(self.canvas):
            self.canvas.focus_artboard()

    def _cancel_preview(self):
        if self.current_preview:
            self.current_preview.set()
        self.next_preview = self.deferred_preview = None

    def preview(self, key):
        # Prioritize the latest active artwork over speculative overview work.
        self._cancel_preview()
        self.canvas.cache.cancel()
        self.canvas.clear_image("Rendering preview…")
        self.artwork_color.setText("Reading…")
        self.picture_row.hide()
        self.next_preview = key
        self._start_preview()

    def _start_preview(self):
        if self._closing or self.current_preview or not self.next_preview:
            return
        key, self.next_preview = self.next_preview, None
        p = self.profiles[key]
        cancel = self.current_preview = Event()
        path, index, crop = Path(p.file_path), p.source_page_index, p.crop
        cached = self.canvas.cache.lookup(key)

        def read():
            if cached and source_stamp(path) == cached[1].revision:
                return cached
            if large_source(path):
                doc = self.workers.renderer.call("preview", path, index, crop, cancelled=cancel.is_set)
            else:
                doc = load_document(path, index, preview_only=True, cancelled=cancel.is_set, crop=crop,
                                    with_colors=True)
            if cancel.is_set():
                return None
            source = doc.profile
            return preview_image(doc.image), SourcePage(
                source.source_revision, source.original_width_mm, source.original_height_mm, source.source_page_count,
                doc.colors, doc.pictures)

        def finished(result, error):
            self.current_preview = None
            if not self._closing and not cancel.is_set() and key == self.active:
                if error:
                    self.canvas.cache.fail(key)
                    self.show_colors(None)
                    self._refresh(keep_message=True)
                    self.canvas.message = "Preview unavailable · See Activity log"
                    self.canvas.update()
                    self.log(f"[WARN] Cannot render {p.file_path}: {error_message(error)}")
                else:
                    image, page = result
                    self.canvas.cache.remember(key, image, page)
                    self.canvas.set_image(image)
                    self.show_colors(page.colors)
                    if self._exporting:
                        self.deferred_preview = key, page
                    else:
                        self.accept_preview(key, page)
            self._start_preview()
            self.canvas.cache.start()
        self.workers.start(read, finished)

    def accept_preview(self, key, page):
        if key != self.active or key not in self.profiles:
            return
        p = self.profile
        before = p.source_revision
        changed = p.refresh_source(page)
        restored = p.validation_state == "missing"
        if restored:
            p.validation_state = "pending"
        if restored or changed or before != p.source_revision:
            self._title()
            self.tree.refresh(key)
            self.schedule_recovery()
            self._refresh()
        else:
            self._refresh(keep_message=True)
