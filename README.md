# andrewsha-backlight

Личный редактор RGB-подсветки для моего ПК и MacBook. Работает без OpenRGB, Razer Synapse и RGB Fusion.
Код рассчитан на конкретное железо:

- **ПК и MacBook:** Razer BlackWidow V4.
- **Только ПК:** AORUS FI32Q, MSI MAG X870 TOMAHAWK WIFI и G.Skill DDR5 (2 × 48 ГБ).

## Запуск

- **[Windows x64](tools/README.windows.md):** распакуй ZIP, запусти `install-service.bat`, затем `andrewsha-light-editor.exe`. Для ОЗУ нужен [PawnIO](https://pawnio.eu/).
- **[macOS 14+](MACOS.md):** распакуй [ZIP для Apple Silicon и Intel](https://github.com/Xoma163/andrewsha-backlight/releases/latest/download/andrewsha-light-macos-universal.zip), перенеси `andrewsha-light.app` в «Программы» и открой.

Выдели светодиоды, выбери цвет или эффект и нажми **Применить**.
При выходе редактор отменяет автоматический предпросмотр на устройствах. Явное **Применить** не сохраняет профиль на диск.
В **Настройки → События** выбери действия при блокировке, разблокировке, засыпании, пробуждении и выключении.
Для блокировки, разблокировки и автопрофилей оставь редактор в трее или строке меню.
Команда **Выход** в этом меню закрывает редактор без подтверждения и отбрасывает несохранённые правки профиля и настроек.

В **Настройки → Профили** перед загрузкой копии можно сохранить текущие правки настроек и импортированные профили.
Для ORP без пригодного имени редактор подберёт свободное имя «Импортированный профиль».

[Подсветка в Dota 2](tools/README.windows.md#dota-2) · Обновления: **Настройки → О программе**.

## Сборка Windows

Нужны Python 3.11 x64 и `uv`. Распакуй `SmbusPIIX4.bin` и `COPYING` из [PawnIO.Modules 0.2.12](https://github.com/namazso/PawnIO.Modules/releases/tag/0.2.12) в `%LOCALAPPDATA%\andrewsha-light\modules\0.2.12\`.
Запусти `.\tools\build.ps1` в PowerShell. Результат — в `dist\`.

## License

andrewsha-backlight is licensed under the [WTFPL v2](https://www.wtfpl.net/txt/copying/). [Third-party components](THIRD_PARTY.md) retain their own licenses.
