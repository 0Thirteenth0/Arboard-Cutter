import sys
import tempfile
import unittest
from pathlib import Path
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest import mock

from src.artboard_cutter_core import illustrator_integration as integration


class IllustratorIntegrationTests(unittest.TestCase):
    def test_non_ai_files_do_not_use_illustrator(self):
        self.assertIsNone(integration.get_illustrator_artboard_names(Path("sample.pdf"), require_running=True))

    def test_subprocess_artboard_names_are_parsed(self):
        result = SimpleNamespace(returncode=0, stdout='["Front", "Back"]')
        with mock.patch.object(integration.subprocess, "run", return_value=result) as run:
            names = integration._get_illustrator_artboard_names_subprocess(Path("sample.ai"), 5, require_running=True)

        self.assertEqual(names, ["Front", "Back"])
        self.assertEqual(run.call_args.args[0][2:], [str(Path("sample.ai").resolve()), "--require-running"])

    def test_timeout_cannot_terminate_a_concurrent_illustrator_launch(self):
        processes = {10}

        def launch_other_session(command, **kwargs):
            if command[0] == "tasklist":
                output = "".join(f'"Illustrator.exe","{pid}"\n' for pid in processes)
                return SimpleNamespace(returncode=0, stdout=output)
            processes.add(42)
            raise TimeoutExpired(command, 1)

        with mock.patch.object(integration.subprocess, "run", side_effect=launch_other_session) as run:
            names = integration._get_illustrator_artboard_names_subprocess(Path("sample.ai"), 1)
        self.assertIsNone(names)
        self.assertEqual(processes, {10, 42})
        self.assertEqual([call.args[0][0] for call in run.call_args_list], [sys.executable])


class _Collection(list):
    """One-based COM-style collection."""

    @property
    def Count(self):
        return len(self)

    def Item(self, index):
        return self[index - 1]


class IllustratorOwnershipTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory).resolve() / "panels.ai"
        self.path.touch()
        self.other = self.path.with_name("other.ai")
        self.other.touch()
        self.docs = _Collection()
        self.app = mock.Mock(spec_set=["Documents", "Open"])
        self.app.Documents = self.docs
        self.client = mock.Mock(spec_set=["GetActiveObject", "Dispatch"])
        self.client.GetActiveObject.return_value = self.client.Dispatch.return_value = self.app
        self.com = mock.Mock(spec_set=["CoInitializeEx", "COINIT_APARTMENTTHREADED", "CoUninitialize"])
        self.enterContext(mock.patch.dict(sys.modules, {
            "pythoncom": self.com,
            "win32com": SimpleNamespace(client=self.client),
            "win32com.client": self.client,
        }))
        self.enterContext(mock.patch.object(sys, "platform", "win32"))
        self.enterContext(mock.patch.object(sys, "frozen", True, create=True))
        self.enterContext(mock.patch.object(integration.subprocess, "run", side_effect=AssertionError("Unexpected process")))

    def document(self, path, *, saved=True):
        doc = mock.Mock(spec_set=["FullName", "Saved", "Artboards", "Close"])
        doc.FullName = str(path)
        doc.Saved = saved
        doc.Artboards = _Collection([SimpleNamespace(Name="Front"), SimpleNamespace(Name="Back")])
        return doc

    def lookup(self):
        return integration.get_illustrator_artboard_names(self.path, require_running=True)

    def test_running_only_never_launches_illustrator_when_session_is_gone(self):
        self.client.GetActiveObject.side_effect = RuntimeError("no running COM object")
        self.assertIsNone(self.lookup())
        self.client.GetActiveObject.assert_called_once_with("Illustrator.Application")
        self.client.Dispatch.assert_not_called()
        self.com.CoInitializeEx.assert_called_once_with(self.com.COINIT_APARTMENTTHREADED)
        self.com.CoUninitialize.assert_called_once_with()

    def test_com_initialization_failure_leaves_thread_state_untouched(self):
        self.com.CoInitializeEx.side_effect = RuntimeError("COM initialization failed")
        self.assertIsNone(self.lookup())
        self.client.GetActiveObject.assert_not_called()
        self.com.CoUninitialize.assert_not_called()

    def test_reuses_open_document_without_closing_even_with_unsaved_edits(self):
        for saved in (True, False):
            with self.subTest(saved=saved):
                existing = self.document(self.path, saved=saved)
                self.docs[:] = [self.document(self.other), existing]
                self.app.Open.return_value = existing
                self.assertEqual(self.lookup(), ["Front", "Back"])
                self.app.Open.assert_not_called()
                existing.Close.assert_not_called()

    def test_alias_of_open_document_is_reused(self):
        existing = self.document(self.other)
        self.docs.append(existing)
        with mock.patch.object(Path, "samefile", return_value=True) as samefile:
            self.assertEqual(self.lookup(), ["Front", "Back"])
        samefile.assert_called_once()
        self.app.Open.assert_not_called()
        existing.Close.assert_not_called()

    def test_unknown_document_path_prevents_an_ambiguous_open(self):
        self.docs.append(self.document("Untitled-1"))
        self.assertIsNone(self.lookup())
        self.app.Open.assert_not_called()

    def test_user_opens_target_while_looking_up_aliases(self):
        self.docs.append(self.document(self.other))
        existing = self.document(self.path)
        self.app.Open.return_value = existing

        def other_file(path):
            self.docs.append(existing)
            return False

        with mock.patch.object(Path, "samefile", side_effect=other_file):
            self.assertIsNone(self.lookup())
        self.app.Open.assert_not_called()
        existing.Close.assert_not_called()

    def test_matching_new_unmodified_document_closed_once_without_forced_discard(self):
        existing = self.document(self.other)
        self.docs.append(existing)
        new = self.document(self.path)

        def open_file(path):
            self.docs.insert(0, new)
            return new

        self.app.Open.side_effect = open_file
        self.assertEqual(self.lookup(), ["Front", "Back"])
        self.app.Open.assert_called_once_with(str(self.path))
        existing.Close.assert_not_called()
        new.Close.assert_called_once_with(3)

    def test_concurrent_document_activity_prevents_close(self):
        for activity in ("edit", "open another", "document not added", "rename"):
            with self.subTest(activity=activity):
                self.docs.clear()
                new = self.document(self.path)

                def open_file(path, activity=activity, new=new):
                    if activity != "document not added":
                        self.docs.append(new)
                    if activity == "open another":
                        self.docs.append(self.document(self.other))
                    elif activity == "edit":
                        new.Saved = False
                    elif activity == "rename":
                        new.FullName = str(self.other)
                    return new

                self.app.Open.side_effect = open_file
                names = self.lookup()
                self.assertEqual(names, None if activity == "rename" else ["Front", "Back"])
                new.Close.assert_not_called()

    def test_cannot_close_unrelated_document_returned_by_open(self):
        existing = self.document(self.other)
        self.docs.append(existing)
        self.app.Open.return_value = existing
        self.assertIsNone(self.lookup())
        existing.Close.assert_not_called()

    def test_failed_close_does_not_retry_with_unsafe_default(self):
        new = self.document(self.path)
        new.Close.side_effect = RuntimeError("Close cancelled")

        def open_file(path):
            self.docs.append(new)
            return new

        self.app.Open.side_effect = open_file
        self.assertEqual(self.lookup(), ["Front", "Back"])
        new.Close.assert_called_once_with(3)


if __name__ == "__main__":
    unittest.main()
