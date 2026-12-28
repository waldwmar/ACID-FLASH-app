import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from src.core.mobile_pairing import MobilePairingServer


class MobilePairingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.server = MobilePairingServer(
            port=0, backup_dir=root / "backups", files_dir=root / "files",
            inbox_dir=root / "inbox", apk_queue_dir=root / "apk-queue")
        self.server.start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def _request(self, path, method="GET", payload=None, token=True, raw=None):
        data = raw if raw is not None else (
            json.dumps(payload).encode() if payload is not None else None)
        request = urllib.request.Request(self.base + path, data=data, method=method)
        if token:
            request.add_header("X-Acid-Token", self.server.token)
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode())

    def test_pairing_uri_contains_token_and_port(self):
        uri = self.server.pairing_uri()
        self.assertTrue(uri.startswith("acidflash://pair?"))
        self.assertIn(f"port={self.server.port}", uri)
        self.assertIn("token=", uri)

    def test_unauthorized_without_token(self):
        with self.assertRaises(Exception):
            self._request("/api/ping", token=False)

    def test_ping_device_and_operation_flow(self):
        self.assertTrue(self._request("/api/ping")["ok"])
        device = self._request("/api/device", "POST", {"device_id": "x", "model": "Test"})
        self.assertEqual(device["device_id"], "x")
        created = self._request("/api/operations", "POST", {"type": "backup"})
        op_id = created["operation"]["id"]
        ops = self._request("/api/operations")["operations"]
        self.assertEqual(ops[0]["id"], op_id)

    def test_confirmation_flow(self):
        operation = self.server.add_operation("Flash", needs_confirmation=True)
        result = self._request(
            f"/api/operations/{operation['id']}/confirm", "POST", {"approved": True})
        self.assertEqual(result["operation"]["status"], "running")

    def test_backup_upload(self):
        result = self._request(
            "/api/backup?name=test.zip", "POST", raw=b"PK\x03\x04hello")
        self.assertTrue(result["ok"])
        self.assertTrue((Path(self.tmp.name) / "backups" / "test.zip").exists())


    def _download(self, path):
        request = urllib.request.Request(self.base + path)
        request.add_header("X-Acid-Token", self.server.token)
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.read()

    def test_files_both_ways(self):
        root = Path(self.tmp.name)
        source = root / "poznamka.txt"
        source.write_text("z PC do telefonu", encoding="utf-8")
        self.server.offer_file(source)
        files = self._request("/api/files")["files"]
        self.assertEqual(files[0]["name"], "poznamka.txt")
        self.assertEqual(self._download("/api/files/poznamka.txt"),
                         "z PC do telefonu".encode())
        result = self._request("/api/files?name=fotka.jpg", "POST", raw=b"JPEGDATA")
        self.assertTrue(result["ok"])
        self.assertEqual((root / "inbox" / "fotka.jpg").read_bytes(), b"JPEGDATA")

    def test_apk_queue_and_result(self):
        root = Path(self.tmp.name)
        apk = root / "app.apk"
        apk.write_bytes(b"PK\x03\x04apk")
        self.server.queue_apk(apk)
        queue = self._request("/api/apk-queue")["apk"]
        self.assertEqual(queue[0]["name"], "app.apk")
        self.assertIn("sha256", queue[0])
        self.assertEqual(self._download("/api/apk-queue/app.apk"), b"PK\x03\x04apk")
        result = self._request(
            "/api/apk-queue/app.apk/result", "POST", {"status": "installed"})
        self.assertTrue(result["ok"])
        history = self._request("/api/history")["history"]
        self.assertTrue(any("Instalace app.apk" in h["title"] for h in history))

    def test_backups_list_download_and_history(self):
        self._request("/api/backup?name=zaloha.zip", "POST", raw=b"PKzip")
        backups = self._request("/api/backups")["backups"]
        self.assertEqual(backups[0]["name"], "zaloha.zip")
        self.assertEqual(self._download("/api/backups/zaloha.zip"), b"PKzip")
        self._request("/api/history", "POST",
                      {"title": "Záloha obnovena v telefonu", "status": "hotovo"})
        history = self._request("/api/history")["history"]
        self.assertEqual(history[0]["title"], "Záloha obnovena v telefonu")

    def test_cancel_operation_and_info(self):
        operation = self.server.add_operation("Debloat", op_type="debloat",
                                              needs_confirmation=True)
        result = self._request(f"/api/operations/{operation['id']}/cancel", "POST", {})
        self.assertEqual(result["operation"]["status"], "cancelled")
        info = self._request("/api/info")
        self.assertEqual(info["protocol"], 2)
        self.assertIn("apk-queue", info["capabilities"])

    def test_path_traversal_blocked(self):
        with self.assertRaises(Exception):
            self._download("/api/files/..%2F..%2Fetc%2Fpasswd")


if __name__ == "__main__":
    unittest.main()
