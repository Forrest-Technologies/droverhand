"""Check what the desktop template build asks E2B for, without a network or a key."""

import importlib.util
import os
from pathlib import Path
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("build", Path(__file__).with_name("e2b-build-desktop-template.py"))
build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build)


class DesktopTemplateBuildTests(unittest.TestCase):
    def run_build(self, *arguments):
        calls = []

        def answer(api, key, method, path, body=None):
            calls.append((api, method, path, body))
            if path == "/v3/templates":
                return {"templateID": "tpl", "buildID": "bld"}
            if path.endswith("/status"):
                return {"status": "ready"}
            return {}

        environment = {"E2B_API_KEY": "e2b_generated_for_test"}
        with mock.patch.object(build, "call", answer), mock.patch.object(build.time, "sleep"), \
                mock.patch.dict(os.environ, environment), mock.patch("sys.argv", ["build", *arguments]):
            build.main()
        return calls

    def test_the_default_is_the_small_desktop_built_from_the_public_desktop(self):
        calls = self.run_build()

        self.assertEqual(calls[0][1:], ("POST", "/v3/templates", {"name": "drover-desktop", "cpuCount": 2, "memoryMB": 2048}))
        self.assertEqual(calls[1][1:], ("POST", "/v2/templates/tpl/builds/bld", {"fromTemplate": "desktop"}))
        self.assertEqual(calls[2][2], "/templates/tpl/builds/bld/status")
        self.assertEqual(calls[0][0], "https://api.e2b.app")

    def test_the_size_can_be_chosen(self):
        calls = self.run_build("--cpu", "4", "--memory-mb", "4096")

        self.assertEqual(calls[0][3], {"name": "drover-desktop", "cpuCount": 4, "memoryMB": 4096})

    def test_a_missing_key_stops_before_any_request(self):
        with mock.patch.dict(os.environ, {"E2B_API_KEY": ""}), mock.patch("sys.argv", ["build"]), \
                mock.patch.object(build, "call") as call:
            with self.assertRaises(SystemExit):
                build.main()
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
