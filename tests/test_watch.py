import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import a1_watch as w


class Watch(unittest.TestCase):
    def setUp(self):
        example = Path("config.env.example").read_text()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        Path("test.pub").write_text("ssh-ed25519 dummy")
        self.env = example.replace("REPLACE_ME", "dummy").replace(
            "/absolute/path/to/ssh-key.pub", "test.pub").replace(
            "DISCORD_WEBHOOK_URL=", "DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/1/dummy")
        Path("config.env").write_text(self.env.replace("DRY_RUN=1", "DRY_RUN=0"))
        self.api = self.enterContext(patch.object(w, "oci"))
        self.send = self.enterContext(patch.object(w, "notify"))

    def test_dry(self):
        Path("config.env").write_text(self.env)
        self.api.return_value = []
        self.assertEqual(w.run("run"), 0)
        self.assertEqual(self.api.call_count, 1)

    def test_capacity_then_success(self):
        self.api.side_effect = [[], w.ApiError("Out of host capacity"), [],
                                {"lifecycle-state": "PROVISIONING"}]
        for _ in range(3):
            self.assertEqual(w.run("run"), 0)
        self.assertEqual(self.api.call_count, 4)
        self.send.assert_called_once()

    def test_retry_only_notification(self):
        self.api.side_effect = [[], {"lifecycle-state": "RUNNING"}]
        self.send.side_effect = [TimeoutError(), None]
        self.assertEqual(w.run("run"), 1)
        self.assertEqual(w.run("run"), 0)
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(self.send.call_count, 2)

    def test_timeout(self):
        self.api.side_effect = [[], TimeoutError()]
        with self.assertRaises(TimeoutError):
            w.run("run")
        self.assertEqual(w.run("run"), 1)
        self.assertEqual(self.api.call_count, 2)

    def test_backoff(self):
        self.api.side_effect = [[], w.ApiError("TooManyRequests")]
        self.assertEqual(w.run("run"), 1)
        self.assertEqual(w.run("run"), 0)
        self.assertEqual(self.api.call_count, 2)

    def test_existing(self):
        self.api.return_value = [{"display-name": "oracle-instance-a1", "lifecycle-state": "STOPPED"}]
        self.assertEqual(w.run("run"), 0)
        self.assertEqual(self.api.call_count, 1)

    def test_limit(self):
        self.api.return_value = [{"display-name": "other", "lifecycle-state": "RUNNING",
                                  "shape": w.SHAPE, "shape-config": {"ocpus": 1, "memory-in-gbs": 6}}]
        self.assertEqual(w.run("run"), 1)
        self.assertEqual(self.api.call_count, 1)

    def test_status(self):
        self.assertEqual(w.run("status"), 0)
        self.api.assert_not_called()

    def test_image(self):
        self.api.side_effect = [{"operating-system": "Ubuntu", "operating-system-version": "test",
                                 "display-name": "old"}, [{"display-name": "new", "id": "test"}]]
        self.assertEqual(w.run("image"), 0)
        self.assertFalse(w.STATE.exists())
