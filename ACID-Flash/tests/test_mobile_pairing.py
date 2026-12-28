import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from src.core.mobile_pairing import MobilePairingServer


class MobilePairingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = MobilePairingServer(port=0, backup_dir=Path(self.tmp.name))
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
        self.assertTrue((Path(self.tmp.name) / "test.zip").exists())


if __name__ == "__main__":
    unittest.main()
