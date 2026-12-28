"""Párovací server pro Android aplikaci ACID FLASH APK.

Desktop zobrazí QR kód (acidflash://pair?host=IP&port=PORT&token=TOKEN&name=PC),
telefon ho naskenuje a dál komunikuje přes HTTP v místní síti s tokenem
v hlavičce X-Acid-Token. Citlivé operace čekají na potvrzení na telefonu.

Endpointy:
  GET  /api/ping                     – ověření spojení
  POST /api/device                   – registrace telefonu
  GET  /api/operations               – stav operací
  POST /api/operations               – požadavek z telefonu (záloha, instalace…)
  POST /api/operations/<id>/confirm  – potvrzení/odmítnutí na telefonu
  POST /api/backup?name=soubor.zip   – příjem zálohovacího balíčku z telefonu
"""
from __future__ import annotations

import json
import secrets
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse


def local_ip() -> str:
    """IP adresa PC v místní síti (pro QR kód)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


class MobilePairingServer:
    """Malý HTTP server v místní síti pro mobilní aplikaci."""

    def __init__(self, port: int = 8766, backup_dir: Path | None = None,
                 pc_name: str = "ACID FLASH PC") -> None:
        self.port = port
        self.pc_name = pc_name
        self.token = secrets.token_urlsafe(24)
        self.backup_dir = backup_dir or Path.home() / "ACID-Flash-backups"
        self.devices: dict[str, dict] = {}
        self.operations: list[dict] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # --- QR párování -------------------------------------------------------
    def pairing_uri(self) -> str:
        return (
            "acidflash://pair"
            f"?host={local_ip()}&port={self.port}"
            f"&token={quote(self.token)}&name={quote(self.pc_name)}"
        )

    def pairing_qr_png(self, path: Path) -> Path:
        """Vygeneruje QR kód párování jako PNG (segno je přibalené)."""
        import segno

        qr = segno.make(self.pairing_uri(), error="m")
        qr.save(str(path), scale=8, border=2)
        return path

    # --- operace -----------------------------------------------------------
    def add_operation(self, title: str, op_type: str = "generic",
                      needs_confirmation: bool = False) -> dict:
        operation = {
            "id": uuid.uuid4().hex[:12],
            "title": title,
            "type": op_type,
            "status": "waiting_confirmation" if needs_confirmation else "running",
            "progress": 0,
            "created": time.time(),
        }
        self.operations.append(operation)
        return operation

    def update_operation(self, op_id: str, progress: int, status: str | None = None) -> None:
        for operation in self.operations:
            if operation["id"] == op_id:
                operation["progress"] = max(0, min(100, progress))
                if status:
                    operation["status"] = status
                elif progress >= 100:
                    operation["status"] = "done"

    # --- HTTP --------------------------------------------------------------
    def start(self) -> None:
        if self._server is not None:
            return
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # tichý server
                pass

            def _authorized(self) -> bool:
                return self.headers.get("X-Acid-Token") == outer.token

            def _send_json(self, payload: dict, code: int = 200) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                if not length:
                    return {}
                try:
                    return json.loads(self.rfile.read(length).decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    return {}

            def do_GET(self):  # noqa: N802
                if not self._authorized():
                    return self._send_json({"error": "unauthorized"}, 401)
                path = urlparse(self.path).path
                if path == "/api/ping":
                    return self._send_json(
                        {"ok": True, "name": outer.pc_name, "app": "ACID FLASH"})
                if path == "/api/operations":
                    return self._send_json({"operations": outer.operations})
                return self._send_json({"error": "not found"}, 404)

            def do_POST(self):  # noqa: N802
                if not self._authorized():
                    return self._send_json({"error": "unauthorized"}, 401)
                parsed = urlparse(self.path)
                path = parsed.path
                if path == "/api/device":
                    device = self._read_json()
                    device_id = device.get("device_id") or uuid.uuid4().hex
                    outer.devices[device_id] = device
                    return self._send_json({"ok": True, "device_id": device_id})
                if path == "/api/operations":
                    request = self._read_json()
                    operation = outer.add_operation(
                        title=request.get("title") or request.get("type") or "Operace",
                        op_type=request.get("type") or "generic",
                    )
                    operation["params"] = request.get("params") or {}
                    operation["source"] = "phone"
                    return self._send_json({"ok": True, "operation": operation})
                if path.startswith("/api/operations/") and path.endswith("/confirm"):
                    op_id = path.split("/")[3]
                    approved = bool(self._read_json().get("approved"))
                    for operation in outer.operations:
                        if operation["id"] == op_id:
                            operation["status"] = "running" if approved else "rejected"
                            return self._send_json({"ok": True, "operation": operation})
                    return self._send_json({"error": "operation not found"}, 404)
                if path == "/api/backup":
                    name = Path(parse_qs(parsed.query).get("name", ["backup.zip"])[0]).name
                    length = int(self.headers.get("Content-Length") or 0)
                    outer.backup_dir.mkdir(parents=True, exist_ok=True)
                    target = outer.backup_dir / name
                    with target.open("wb") as handle:
                        remaining = length
                        while remaining > 0:
                            chunk = self.rfile.read(min(65536, remaining))
                            if not chunk:
                                break
                            handle.write(chunk)
                            remaining -= len(chunk)
                    return self._send_json(
                        {"ok": True, "saved": str(target), "size": target.stat().st_size})
                return self._send_json({"error": "not found"}, 404)

        self._server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            self._thread = None

    @property
    def running(self) -> bool:
        return self._server is not None
