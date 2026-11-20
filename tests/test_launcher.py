import importlib
import sys
import unittest
from unittest.mock import patch

import uvicorn


class WindowedBuildTests(unittest.TestCase):
    """A PyInstaller --windowed build has no console: sys.stdout/stderr are None.

    Uvicorn's default log formatter calls sys.stdout.isatty() while building its
    config, which crashed the packaged app before it ever opened a window.
    """

    @staticmethod
    def streams_after_import_without_console():
        """Reload the launcher with no console and capture what it installed.

        The streams must be read inside the patch: leaving it restores the real
        ones, and asserting on those would pass without testing anything.
        """
        with patch.object(sys, "stdout", None), patch.object(sys, "stderr", None):
            importlib.reload(importlib.import_module("launcher"))
            return sys.stdout, sys.stderr

    def test_missing_console_streams_are_replaced_on_import(self):
        for stream in self.streams_after_import_without_console():
            self.assertIsNotNone(stream)
            self.assertIsInstance(stream, importlib.import_module("launcher").NullStream)
            self.assertFalse(stream.isatty())
            stream.write("writing must not raise")
            stream.flush()

    def test_printing_without_a_console_does_not_raise(self):
        launcher = importlib.import_module("launcher")
        with patch.object(sys, "stdout", launcher.NullStream()):
            print("no console here")       # a bare None stdout would raise here

    def test_server_config_builds_when_stdout_is_not_a_terminal(self):
        launcher = importlib.import_module("launcher")
        with patch.object(uvicorn, "Server") as server, \
             patch.object(launcher.threading, "Thread"):
            launcher.serve(8123)
        config = server.call_args.args[0]
        # Uvicorn only probes the stream when it owns the logging config.
        self.assertIsNone(config.log_config)
        self.assertFalse(config.access_log)

    def test_log_file_lives_beside_the_token_not_in_the_install_folder(self):
        path = importlib.import_module("launcher").log_path()
        self.assertEqual(path.name, "arsip.log")
        self.assertEqual(path.parent.name, "Arsip")
        self.assertTrue(path.parent.is_dir())


if __name__ == "__main__":
    unittest.main()
