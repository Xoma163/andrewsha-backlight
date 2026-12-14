"""Read service state without starting the driver or opening hardware."""

import pywintypes
import win32service as scm


def service_state(name):
    try:
        manager = scm.OpenSCManager(None, None, scm.SC_MANAGER_CONNECT)
        try:
            service = scm.OpenService(manager, name, scm.SERVICE_QUERY_STATUS)
            try:
                return scm.QueryServiceStatus(service)[1]
            finally:
                scm.CloseServiceHandle(service)
        finally:
            scm.CloseServiceHandle(manager)
    except pywintypes.error as error:
        if error.winerror == 1060:
            return None
        raise


def service_report():
    lines = []
    for name, missing, stopped in (
        ("AndrewshaLight", "Запусти install-service.bat.", "Запусти службу в «Службах» Windows."),
        ("PawnIO", "Для ОЗУ установи драйвер с pawnio.eu.", "Проверь драйвер, если ОЗУ недоступно."),
    ):
        try:
            state = service_state(name)
        except pywintypes.error as error:
            lines.append(f"{name}: не удалось проверить (код {error.winerror}).")
            continue
        if state is None:
            lines.append(f"{name}: отсутствует. {missing}")
        elif state == scm.SERVICE_RUNNING:
            lines.append(f"{name}: работает.")
        elif state == scm.SERVICE_STOPPED:
            lines.append(f"{name}: остановлен. {stopped}")
        else:
            lines.append(f"{name}: состояние Windows {state}.")
    return lines
