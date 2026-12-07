# MTS Link · 2.0

Настольное приложение для сохранения доступных вам записей МТС Линк / Webinar.
React + TypeScript, светлая и тёмная темы, отдельная иконка Windows.

## Запуск

Откройте `MTSLink.lnk` в корне проекта или `dist/win-unpacked/MTSLink.exe`.
Python включён в сборку. Для сборки дорожек нужны FFmpeg и FFprobe в PATH.
Сохраняйте всю папку `win-unpacked`: exe использует соседние ресурсы и библиотеки.
Прежний `python main.py` открывает эту же сборку, включая запуск из ScriptLauncher.

Добавьте ссылки на записи, по одной на строку, выберите папку и нажмите
«Скачать всё». Есть последовательная очередь, этапы обработки, отмена,
повтор после ошибки, журнал и все готовые файлы записи. Ошибка одной записи
не останавливает остальные. Уже существующие файлы не перезаписываются.
Смена папки применяется к следующим добавленным заданиям.

При закрытии во время загрузки приложение предлагает продолжить или остановить
свои процессы. Очередь хранится только в текущей сессии; настройки темы и папки
сохраняются в профиле приложения. Токены ссылок скрыты в интерфейсе и журнале.
Приложение не извлекает cookies браузера и не обходит ограничения доступа.

## Разработка и проверка

Node.js 24, Python 3.14, FFmpeg/FFprobe в PATH. Зависимости фиксированы:

```powershell
python -m venv .build-env
.\.build-env\Scripts\python.exe -m pip install -r requirements-dev.txt -r requirements-build.txt
npm ci
.\.build-env\Scripts\python.exe -m pytest tests -q
npm run test:ui
npm run dist
$env:MTSLINK_EXECUTABLE = (Resolve-Path dist/win-unpacked/MTSLink.exe).Path
npm run test:ui
Remove-Item Env:MTSLINK_EXECUTABLE
node scripts/clean.cjs --deps
```

Тесты используют собственный локальный HTTP-сервер и искусственные записи;
не обращаются к личным записям или внешнему API. Подробности, ограничения
и результаты: [docs/MIGRATION.md](docs/MIGRATION.md).
