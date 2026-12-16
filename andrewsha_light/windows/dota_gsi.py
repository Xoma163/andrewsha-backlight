"""Loopback-only Dota Game State Integration, owned by the interactive editor."""

import json
import re
import secrets
import socket
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from time import monotonic

from ..core.dota import STALE_SECONDS, parse_match

PORT = 47652
KEY_FILE = "dota-gsi.key"
CFG_FILE = "gamestate_integration_andrewsha_light.cfg"
MAX_BODY = 256 * 1024


def read_key(folder):
    key = (folder / KEY_FILE).read_text(encoding="ascii").strip()
    if not re.fullmatch("[0-9a-f]{48}", key):
        raise ValueError("Повреждён ключ Dota 2.")
    return key


def _config(key):
    return f'''"andrewsha-light"
{{
    "uri" "http://127.0.0.1:{PORT}/"
    "timeout" "2.0"
    "buffer" "0.05"
    "throttle" "0.1"
    "heartbeat" "1.0"
    "data"
    {{
        "auth" "1"
        "provider" "1"
        "map" "1"
        "player" "1"
        "hero" "1"
        "abilities" "1"
        "items" "1"
    }}
    "auth" {{ "token" "{key}" }}
}}
'''


def cfg_path(game):
    return game / "game/dota/cfg/gamestate_integration" / CFG_FILE


def cfg_ready(folder, game):
    """Only show success for the editor's own configuration and matching key."""
    target = cfg_path(game)
    if not target.exists():
        return False
    try:
        key = read_key(folder)
    except FileNotFoundError as e:
        raise ValueError("В папке игры есть файл подключения, но в папке редактора нет его ключа.") from e
    if target.read_text(encoding="utf-8") != _config(key):
        raise ValueError("Файл подключения отличается от настроек редактора. Проверь папку игры и ключ.")
    return True


def install_cfg(folder, game):
    """Create just our integration. Do not edit Steam settings or third-party files."""
    if not (game / "game/dota/cfg").is_dir():
        raise ValueError("Выбери папку «dota 2 beta» с подпапкой game/dota/cfg.")
    target = cfg_path(game)
    target.parent.mkdir(exist_ok=True)
    if target.exists():
        cfg_ready(folder, game)
        return target
    key_path = folder / KEY_FILE
    if not key_path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        with key_path.open("x", encoding="ascii") as output:
            output.write(secrets.token_hex(24))
    config = _config(read_key(folder))
    with target.open("x", encoding="ascii") as output:
        output.write(config)
    return target


class _Handler(BaseHTTPRequestHandler):
    timeout = 1

    def log_message(self, *args):
        pass  # No request data in logs, even for malformed requests.

    def do_POST(self):
        self.send_response(self.receive())
        self.send_header("Content-Length", "0")
        self.end_headers()

    def receive(self):
        if self.path != "/" or "Origin" in self.headers:
            return 403
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes) != 1 or "Transfer-Encoding" in self.headers or not re.fullmatch(r"[0-9]{1,8}", sizes[0]):
            return 400
        size = int(sizes[0])
        if not 0 < size <= MAX_BODY:
            return 413
        try:
            payload = self.rfile.read(size)
            if len(payload) != size:
                return 400
            data = json.loads(payload)
        except (ValueError, RecursionError):
            return 400
        if not isinstance(data, dict) or not isinstance(data.get("auth"), dict):
            return 403
        token = data["auth"].get("token")
        if not isinstance(token, str) or not token.isascii() or not secrets.compare_digest(token, self.server.key):
            return 403
        provider = data.get("provider")
        if not isinstance(provider, dict) or provider.get("appid") != 570:
            return 400
        now = monotonic()
        self.server.latest = (now, parse_match(data, self.server.match(now)))
        return 200


class Receiver(HTTPServer):
    # On Windows SO_REUSEADDR can allow two listeners on the same address.
    allow_reuse_address = False

    def __init__(self, folder, port=PORT):
        self.key = read_key(folder)
        self.latest = None
        self.closing = False
        self.client = None
        super().__init__(("127.0.0.1", port), _Handler)
        self.worker = Thread(target=self.serve_forever, args=(0.1,), daemon=True, name="Dota GSI")
        self.worker.start()

    def process_request(self, request, client_address):
        self.client = request
        try:
            if self.closing:
                self.shutdown_request(request)
            else:
                super().process_request(request, client_address)
        finally:
            self.client = None

    def handle_error(self, request, client_address):
        # A local client may disconnect in the middle of a POST.
        pass

    def match(self, now=None):
        sample = self.latest
        if sample and (monotonic() if now is None else now) - sample[0] < STALE_SECONDS:
            return sample[1]
        return None

    def close(self):
        # A partial POST must not hold up the editor on exit.
        self.closing = True
        client = self.client
        if client:
            with suppress(OSError):
                client.shutdown(socket.SHUT_RDWR)
        self.shutdown()
        self.server_close()
        self.latest = None
