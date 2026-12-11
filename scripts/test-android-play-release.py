import contextlib
import io
from pathlib import Path
import runpy
import tempfile
import unittest


release = runpy.run_path(Path(__file__).with_name("android-play-release.py"))
publish = release["publish"]
edits = release["EDITS"]


class InternalReleaseTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.bundle = Path(self.directory.name) / "candidate.aab"
        self.bundle.write_bytes(b"bundle")
        self.calls = []
        self.current = []
        self.uploaded_version = 120
        self.fail_commit = False

    def request(self, method, path, body=None, content_type="application/json"):
        if content_type == "application/octet-stream":
            body = body.read()
        self.calls.append((method, path, body))
        if path == edits:
            return {"id": "edit-1"}
        if method == "GET":
            return {"releases": self.current}
        if path.endswith("/bundles?uploadType=media"):
            return {"versionCode": self.uploaded_version}
        if path.endswith(":commit") and self.fail_commit:
            raise RuntimeError("rejected")
        return {}

    def run_publish(self, display="0.1.120-preview.120", channel="preview"):
        with contextlib.redirect_stdout(io.StringIO()):
            publish(self.request, self.bundle, 120, display, channel)

    def test_beta_and_stable_both_release_on_internal(self):
        for suffix, channel, label in (("-preview.120", "preview", "Beta"), ("", "stable", "Stable")):
            with self.subTest(channel=channel):
                self.calls.clear()
                self.run_publish("0.1.120" + suffix, channel)
                self.assertEqual([method for method, _, _ in self.calls], ["POST", "GET", "POST", "PUT", "POST"])
                self.assertEqual(self.calls[2][2], b"bundle")
                self.assertEqual(self.calls[3], ("PUT", edits + "/edit-1/tracks/internal", {
                    "track": "internal",
                    "releases": [{"name": f"{label} 0.1.120{suffix}", "versionCodes": ["120"], "status": "completed"}],
                }))
                self.assertTrue(self.calls[-1][1].endswith(":commit"))

    def test_newer_and_equal_versions_leave_the_track_unchanged(self):
        for code in ("120", "125"):
            self.calls.clear()
            self.current = [{"versionCodes": ["112", code]}]
            self.run_publish()
            self.assertEqual([method for method, _, _ in self.calls], ["POST", "GET", "DELETE"])

    def test_mismatched_bundle_does_not_update_the_track(self):
        self.uploaded_version = 119
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.run_publish()
        self.assertEqual([method for method, _, _ in self.calls], ["POST", "GET", "POST", "DELETE"])

    def test_unsuccessful_commit_discards_edit(self):
        self.fail_commit = True
        with self.assertRaisesRegex(RuntimeError, "rejected"):
            self.run_publish()
        self.assertEqual(self.calls[-1], ("DELETE", edits + "/edit-1", None))


if __name__ == "__main__":
    unittest.main()
