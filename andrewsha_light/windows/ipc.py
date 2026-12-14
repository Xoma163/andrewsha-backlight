"""One bounded JSON message per connection; no object deserialization or network ports."""

import json
import logging
from contextlib import suppress

import pywintypes
import win32con
import win32file
import win32pipe
import win32security

PIPE = r"\\.\pipe\andrewsha-light-v1"
SIZE = 32768


def request(message):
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
            _, reply = win32pipe.TransactNamedPipe(handle, json.dumps(message).encode(), SIZE)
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
                result = engine.request(json.loads(data))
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
