"""Párovací server pro Android aplikaci ACID FLASH APK.

Desktop zobrazí QR kód (acidflash://pair?host=IP&port=PORT&token=TOKEN&name=PC),
telefon ho naskenuje a dál komunikuje přes HTTP v místní síti s tokenem
v hlavičce X-Acid-Token. Cíl je naprostá kompatibilita desktopu a telefonu:
obousměrný přenos souborů, APK fronta z PC, záloha a obnova oběma směry,
průběh a potvrzení operací na telefonu, sdílená historie a vzdálené spuštění
zálohy/instalace/debloatu/rebootu z telefonu. Citlivé operace spuštěné
z desktopu čekají na potvrzení na telefonu; žádné obcházení zámků účtů/FRP.

Endpointy:
  GET  /api/ping                     – ověření spojení
  GET  /api/info                     – verze protokolu a schopnosti
  POST /api/device                   – registrace telefonu
  GET  /api/operations               – stav operací
  POST /api/operations               – požadavek z telefonu (záloha, instalace…)
  POST /api/operations/<id>/confirm  – potvrzení/odmítnutí na telefonu
  POST /api/operations/<id>/cancel   – zrušení operace z telefonu
  POST /api/backup?name=soubor.zip   – příjem zálohovacího balíčku z telefonu
  GET  /api/backups                  – zálohy uložené na PC (ke stažení do telefonu)
  GET  /api/backups/<name>           – stažení zálohy do telefonu (obnova)
  GET  /api/files                    – soubory nabízené z PC do telefonu
  GET  /api/files/<name>             – stažení souboru z PC
  POST /api/files?name=soubor        – příjem souboru z telefonu do PC
  GET  /api/apk-queue                – APK fronta připravená na PC
  GET  /api/apk-queue/<name>         – stažení APK z fronty
  POST /api/apk-queue/<name>/result  – výsledek instalace z telefonu
  GET  /api/history                  – sdílená historie operací a přenosů
  POST /api/history                  – záznam z telefonu do sdílené historie
"""
from __future__ import annotations

import hashlib
import json
import secrets
import shutil
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

PROTOCOL_VERSION = 2

# Typy operací, které z desktopu vyžadují potvrzení na telefonu.
SENSITIVE_OPERATIONS = {"flash", "wipe", "debloat", "reboot", "uninstall", "restore"}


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


def _safe_name(name: str) -> str:
    """Jen název souboru bez cest (ochrana před path traversal)."""
    return Path(unquote(name)).name


def _file_info(path: Path, with_hash: bool = False) -> dict:
    info = {
        "name": path.name,
        "size": path.stat().st_size,
        "modified": path.stat().st_mtime,
    }
    if with_hash:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        info["sha256"] = digest.hexdigest()
    return info


class MobilePairingServer:
    """Malý HTTP server v místní síti pro mobilní aplikaci."""

    def __init__(self, port: int = 8766, backup_dir: Path | None = None,
                 pc_name: str = "ACID FLASH PC",
                 files_dir: Path | None = None,
                 inbox_dir: Path | None = None,
                 apk_queue_dir: Path | None = None,
                 on_operation_request=None) -> None:
        self.port = port
        self.pc_name = pc_name
        self.token = secrets.token_urlsafe(24)
        base = Path.home() / "ACID-Flash-mobile"
        self.backup_dir = backup_dir or Path.home() / "ACID-Flash-backups"
        self.files_dir = files_dir or base / "files"
        self.inbox_dir = inbox_dir or base / "inbox"
        self.apk_queue_dir = apk_queue_dir or base / "apk-queue"
        # Volitelné napojení desktop UI: callback(operation dict) pro požadavky
        # z telefonu (záloha, instalace, debloat, reboot…).
        self.on_operation_request = on_operation_request
        self.devices: dict[str, dict] = {}
        self.operations: list[dict] = []
        self.history: list[dict] = []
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

    # --- operace a historie --------------------------------------------------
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

    def add_history(self, source: str, title: str, status: str = "",
                    detail: str = "") -> dict:
        entry = {
            "id": uuid.uuid4().hex[:12],
            "time": time.time(),
            "source": source,
            "title": title,
            "status": status,
            "detail": detail,
        }
        self.history.insert(0, entry)
        del self.history[200:]
        return entry

    # --- soubory, APK fronta, zálohy (desktop strana) -----------------------
    def offer_file(self, path: Path) -> Path:
        """Zkopíruje soubor do nabídky pro telefon."""
        self.files_dir.mkdir(parents=True, exist_ok=True)
        target = self.files_dir / Path(path).name
        shutil.copy2(path, target)
        self.add_history("pc", f"Soubor pro telefon: {target.name}", "připraveno")
        return target

    def queue_apk(self, path: Path) -> Path:
        """Zařadí APK do fronty k instalaci z telefonu."""
        self.apk_queue_dir.mkdir(parents=True, exist_ok=True)
        target = self.apk_queue_dir / Path(path).name
        shutil.copy2(path, target)
        self.add_operation(f"Instalace {target.name}", op_type="install")
        self.add_history("pc", f"APK do fronty: {target.name}", "čeká na telefon")
        return target

    def _list_dir(self, directory: Path, suffixes: tuple[str, ...] | None = None,
                  with_hash: bool = False) -> list[dict]:
        if not directory.exists():
            return []
        result = []
        for path in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
            if not path.is_file():
                continue
            if suffixes and path.suffix.lower() not in suffixes:
                continue
            result.append(_file_info(path, with_hash=with_hash))
        return result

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

            def _send_file(self, path: Path) -> None:
                if not path.is_file():
                    return self._send_json({"error": "not found"}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(path.stat().st_size))
                self.send_header(
                    "Content-Disposition", f'attachment; filename="{path.name}"')
                self.end_headers()
                with path.open("rb") as handle:
                    shutil.copyfileobj(handle, self.wfile, length=65536)

            def _receive_file(self, directory: Path, name: str) -> Path:
                directory.mkdir(parents=True, exist_ok=True)
                target = directory / _safe_name(name)
                length = int(self.headers.get("Content-Length") or 0)
                with target.open("wb") as handle:
                    remaining = length
                    while remaining > 0:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            break
                        handle.write(chunk)
                        remaining -= len(chunk)
                return target

            def do_GET(self):  # noqa: N802
                if not self._authorized():
                    return self._send_json({"error": "unauthorized"}, 401)
                path = urlparse(self.path).path
                if path == "/api/ping":
                    return self._send_json(
                        {"ok": True, "name": outer.pc_name, "app": "ACID FLASH",
                         "protocol": PROTOCOL_VERSION})
                if path == "/api/info":
                    return self._send_json({
                        "ok": True, "name": outer.pc_name,
                        "protocol": PROTOCOL_VERSION,
                        "capabilities": [
                            "files", "apk-queue", "backups", "history",
                            "operations", "confirm", "cancel",
                        ],
                        "devices": list(outer.devices.values()),
                    })
                if path == "/api/operations":
                    return self._send_json({"operations": outer.operations})
                if path == "/api/history":
                    return self._send_json({"history": outer.history})
                if path == "/api/files":
                    return self._send_json({"files": outer._list_dir(outer.files_dir)})
                if path.startswith("/api/files/"):
                    return self._send_file(outer.files_dir / _safe_name(path[11:]))
                if path == "/api/apk-queue":
                    return self._send_json({
                        "apk": outer._list_dir(
                            outer.apk_queue_dir, suffixes=(".apk",), with_hash=True)})
                if path.startswith("/api/apk-queue/"):
                    return self._send_file(
                        outer.apk_queue_dir / _safe_name(path[len("/api/apk-queue/"):]))
                if path == "/api/backups":
                    return self._send_json({
                        "backups": outer._list_dir(
                            outer.backup_dir, suffixes=(".zip", ".acidbak"))})
                if path.startswith("/api/backups/"):
                    return self._send_file(
                        outer.backup_dir / _safe_name(path[len("/api/backups/"):]))
                return self._send_json({"error": "not found"}, 404)

            def do_POST(self):  # noqa: N802
                if not self._authorized():
                    return self._send_json({"error": "unauthorized"}, 401)
                parsed = urlparse(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)
                if path == "/api/device":
                    device = self._read_json()
                    device_id = device.get("device_id") or uuid.uuid4().hex
                    outer.devices[device_id] = device
                    return self._send_json({"ok": True, "device_id": device_id})
                if path == "/api/operations":
                    request = self._read_json()
                    op_type = request.get("type") or "generic"
                    operation = outer.add_operation(
                        title=request.get("title") or op_type,
                        op_type=op_type,
                    )
                    operation["params"] = request.get("params") or {}
                    operation["source"] = "phone"
                    outer.add_history(
                        "phone", f"Požadavek z telefonu: {operation['title']}", "přijato")
                    if outer.on_operation_request is not None:
                        threading.Thread(
                            target=outer.on_operation_request,
                            args=(operation,), daemon=True).start()
                    return self._send_json({"ok": True, "operation": operation})
                if path.startswith("/api/operations/") and path.endswith("/confirm"):
                    op_id = path.split("/")[3]
                    approved = bool(self._read_json().get("approved"))
                    for operation in outer.operations:
                        if operation["id"] == op_id:
                            operation["status"] = "running" if approved else "rejected"
                            outer.add_history(
                                "phone",
                                f"Operace {operation['title']}",
                                "potvrzena" if approved else "odmítnuta")
                            return self._send_json({"ok": True, "operation": operation})
                    return self._send_json({"error": "operation not found"}, 404)
                if path.startswith("/api/operations/") and path.endswith("/cancel"):
                    op_id = path.split("/")[3]
                    for operation in outer.operations:
                        if operation["id"] == op_id:
                            if operation["status"] in ("done", "rejected", "cancelled"):
                                return self._send_json(
                                    {"ok": True, "operation": operation})
                            operation["status"] = "cancelled"
                            outer.add_history(
                                "phone", f"Operace {operation['title']}", "zrušena")
                            return self._send_json({"ok": True, "operation": operation})
                    return self._send_json({"error": "operation not found"}, 404)
                if path == "/api/backup":
                    name = query.get("name", ["backup.zip"])[0]
                    target = self._receive_file(outer.backup_dir, name)
                    outer.add_history(
                        "phone", f"Záloha z telefonu: {target.name}", "uložena na PC")
                    return self._send_json(
                        {"ok": True, "saved": str(target), "size": target.stat().st_size})
                if path == "/api/files":
                    name = query.get("name", ["soubor"])[0]
                    target = self._receive_file(outer.inbox_dir, name)
                    outer.add_history(
                        "phone", f"Soubor z telefonu: {target.name}", "uložen na PC")
                    return self._send_json(
                        {"ok": True, "saved": str(target), "size": target.stat().st_size})
                if path.startswith("/api/apk-queue/") and path.endswith("/result"):
                    name = _safe_name(path[len("/api/apk-queue/"):-len("/result")])
                    result = self._read_json()
                    status = result.get("status") or "done"
                    outer.add_history(
                        "phone", f"Instalace {name}", status,
                        result.get("message") or "")
                    for operation in outer.operations:
                        if operation["type"] == "install" and name in operation["title"]:
                            outer.update_operation(
                                operation["id"], 100,
                                status="done" if status == "installed" else "failed")
                    return self._send_json({"ok": True})
                if path == "/api/history":
                    entry = self._read_json()
                    saved = outer.add_history(
                        entry.get("source") or "phone",
                        entry.get("title") or "Záznam z telefonu",
                        entry.get("status") or "",
                        entry.get("detail") or "")
                    return self._send_json({"ok": True, "entry": saved})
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
