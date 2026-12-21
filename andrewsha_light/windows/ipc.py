"""One bounded JSON message per connection; no object deserialization or network ports."""

import json
import logging
from base64 import b64decode, b64encode
from contextlib import suppress

import pywintypes
import win32con
import win32file
import win32pipe
import win32security

from ..core.profiles import Scene

PIPE = r"\\.\pipe\andrewsha-light-v1"
SIZE = 32768


def _pack_scene(values):
    # Up to five full scenes (current, base and three events) share one atomic write.
    # All LED indices fit in a byte; the receiving engine still validates each scene.
    scene = Scene(**values)
    scene.validate()
    colors = {zone: b64encode(bytes.fromhex("".join(c[1:] for c in pixels))).decode("ascii")
              for zone, pixels in scene.colors.items()}
    masks = {device: {zone: b64encode(bytes(indices)).decode("ascii") for zone, indices in mask.items()}
             for device, mask in scene.masks.items()}
    return {**values, "colors": colors, "masks": masks}


def _unpack_scene(values):
    colors = {}
    for zone, encoded in values["colors"].items():
        rgb = b64decode(encoded, validate=True)
        if len(rgb) % 3:
            raise ValueError("Неполная RGB-тройка")
        colors[zone] = ["#" + rgb[i:i + 3].hex() for i in range(0, len(rgb), 3)]
    masks = {device: {zone: list(b64decode(encoded, validate=True)) for zone, encoded in mask.items()}
             for device, mask in values["masks"].items()}
    return {**values, "colors": colors, "masks": masks}


def _map_scenes(message, convert):
    result = dict(message)
    for key in ("scene", "base"):
        if key in result:
            result[key] = convert(message[key])
    if "power" in message:
        result["power"] = {key: convert(frame) for key, frame in message["power"].items()}
    return result


def encode_message(message):
    data = json.dumps(message, separators=(",", ":")).encode()
    if len(data) > SIZE:
        compact = _map_scenes(message, _pack_scene)
        data = json.dumps({**compact, "packed": True}, separators=(",", ":")).encode()
    if len(data) > SIZE:
        raise ValueError("Превышен размер сообщения подсветки")
    return data


def decode_message(data):
    if len(data) > SIZE:
        raise ValueError("Превышен размер сообщения подсветки")
    message = json.loads(data)
    if not isinstance(message, dict):
        raise ValueError("Некорректное сообщение подсветки")
    if message.pop("packed", False) is True:
        return _map_scenes(message, _unpack_scene)
    return message


def request(message):
    data = encode_message(message)
    try:
        win32pipe.WaitNamedPipe(PIPE, 1200)
        handle = win32file.CreateFile(
            PIPE, win32con.GENERIC_READ | win32con.GENERIC_WRITE, 0, None,
            win32file.OPEN_EXISTING, win32con.SECURITY_SQOS_PRESENT | win32file.SECURITY_ANONYMOUS, None,
        )
        try:
            if win32pipe.GetNamedPipeServerSessionId(handle) != 0:
                raise RuntimeError("Неизвестный сервер подсветки")
            win32pipe.SetNamedPipeHandleState(handle, win32pipe.PIPE_READMODE_MESSAGE, None, None)
            _, reply = win32pipe.TransactNamedPipe(handle, data, SIZE)
        finally:
            handle.Close()
    except pywintypes.error as e:
        raise RuntimeError(f"Служба подсветки недоступна (код {e.winerror})") from e
    result = json.loads(reply)
    if "error" in result:
        raise RuntimeError(result["error"])
    return result


def create_pipe(owner):
    sid = win32security.ConvertSidToStringSid(win32security.ConvertStringSidToSid(owner))
    attrs = win32security.SECURITY_ATTRIBUTES()
    attrs.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"D:P(A;;GA;;;SY)(A;;GRGW;;;{sid})", win32security.SDDL_REVISION_1,
    )
    return win32pipe.CreateNamedPipe(
        PIPE, win32pipe.PIPE_ACCESS_DUPLEX | win32pipe.FILE_FLAG_FIRST_PIPE_INSTANCE,
        win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
        1, SIZE, SIZE, 1000, attrs,
    )


def serve(pipe, engine):
    while not engine.stopping:
        try:
            try:
                win32pipe.ConnectNamedPipe(pipe, None)
            except pywintypes.error as e:
                if e.winerror != 535:  # client connected between CreateNamedPipe and ConnectNamedPipe
                    raise
            code, data = win32file.ReadFile(pipe, SIZE)
            if code:
                continue
            try:
                result = engine.request(decode_message(data))
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                result = {"error": "Некорректные данные профиля"}
            except (RuntimeError, OSError) as e:
                result = {"error": str(e)[:240]}
            win32file.WriteFile(pipe, json.dumps(result).encode())
            win32file.FlushFileBuffers(pipe)
        except pywintypes.error as e:
            if e.winerror not in (109, 232, 233, 234):
                logging.exception("Pipe I/O failed")
        finally:
            with suppress(pywintypes.error):
                win32pipe.DisconnectNamedPipe(pipe)
