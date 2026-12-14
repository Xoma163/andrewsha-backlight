# Сторонние компоненты

Версии зависимостей зафиксированы в `uv.lock`. В Windows-архиве тексты лицензий находятся в `licenses/`.

- [Python](https://www.python.org/downloads/) — PSF License и уведомления из `Python.txt`.
- [Qt, PySide6 и Shiboken](https://download.qt.io/official_releases/) — © The Qt Company Ltd. и другие участники. Используются на условиях LGPL 3.0. См. `LGPL-3.0.txt` и `GPL-3.0.txt`. Библиотеки поставляются отдельно в `_internal` и могут быть заменены совместимыми сборками. Исходники: [Qt](https://code.qt.io/cgit/qt/), [Qt for Python](https://code.qt.io/cgit/pyside/pyside-setup.git/).
- [cython-hidapi](https://github.com/trezor/cython-hidapi) — BSD, [pywin32](https://github.com/mhammond/pywin32) — лицензии Windows, COM и PythonWin.
- [PyInstaller](https://pyinstaller.org/) — условия использования загрузчика описаны в `PyInstaller.txt`.
- [PawnIO.Modules 0.2.12](https://github.com/namazso/PawnIO.Modules/tree/0.2.12) — модуль `SmbusPIIX4.bin` и `COPYING` лежат в `andrewsha-light-controller/_internal/`. Драйвер устанавливается отдельно.
- [OpenSSL 3](https://www.openssl.org/) — Apache 2.0, © The OpenSSL Project Authors. См. также уведомления Expat и zlib. Библиотеки среды выполнения Microsoft поставляются на условиях Microsoft.

В архиве macOS находятся исходники приложения и установщик. Он получает зависимости при сборке на Mac, включая [PyObjC](https://github.com/ronaldoussoren/pyobjc) и [uv](https://github.com/astral-sh/uv).
