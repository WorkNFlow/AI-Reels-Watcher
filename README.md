# Instagram Reels Research Agent

Автоматический сбор, просмотр (видео + звук) и разбор **Instagram Reels** с помощью ИИ-агента (например, Antigravity `agy` или любой мультимодальной модели).

Работает на **macOS, Windows и Linux**. Обязательное требование — **Google Chrome**.

---

## Что умеет

- Открывает ленту Reels в твоём **обычном видимом Google Chrome** (на отдельном аккаунте для ресёрча).
- **Не использует куки-парсеры и сторонние скрейперы** — видео записывается локально прямо во время воспроизведения в браузере (картинка + звук).
- Проверяет **лайки > порога** (по умолчанию `5000`), отсеивает дубли по URL и **останавливает запись при начале повтора** (loop detection).
- **Сам включает звук** в плеере Reels и следит, чтобы видео не стояло на паузе.
- **Останавливается при капче/предупреждении** Instagram (не пытается их обходить).
- **Возвращает вкладку на главную `https://www.instagram.com/`** после завершения, чтобы последнее видео не крутилось и не ломало рекомендации.
- Пишет отобранные идеи в **Excel (`output/ideas.xlsx`)**, `CSV` и `Markdown`, **сразу удаляет временные `.mp4`**.
- Строит автообновляемую аналитику (`output/analytics.md`): форматы, описание визуала, ключевые слова и тренды.

---

## Требования

- **Python 3.10+**
- **Google Chrome** (обязательно)
- **ffmpeg** (для обрезки петли и записи экрана на Windows/Linux)
  - macOS: `brew install ffmpeg` (плюс встроенный нативный `ScreenCaptureKit` + `Vision` OCR — собирается одной командой ниже)
  - Windows: `winget install Gyan.FFmpeg`
  - Linux: `sudo apt install ffmpeg`
- *(Опционально для Windows/Linux)* **Tesseract OCR** — для автоматического фильтра лайков до записи (`winget install UB-Mannheim.TesseractOCR` / `sudo apt install tesseract-ocr`). Без него ролики просто проходят на анализ.

---

## Быстрый старт (5 минут)

### 1. Установи зависимости Python
```bash
git clone <URL_ТВОЕГО_РЕПО>
cd reels-research-agent
python3 -m pip install -r requirements.txt
```
*(На Windows вместо `python3` можно использовать `py` или `python`.)*

### 2. Настрой свои критерии и конфиг
Скопируй шаблоны и заполни под свой блог:
```bash
cp criteria.example.md criteria.md
cp config.example.yaml config.yaml
```
- В `criteria.md` опиши свою ЦА, ниши, боли и правила отбора.
- В `config.yaml` укажи порог лайков (`min_likes`), язык аккаунта (`en` / `ru`), паузы и размер пачки.

### 3. Подключи Google Chrome

#### Вариант A — **macOS (рекомендуемый нативный режим)**
Работает без `--remote-debugging-port`, без драйверов звука (можно выключить звук ноутбука кнопкой Mute — агент всё равно услышит!).

1. Собери нативный хелпер (один раз):
   ```bash
   swiftc -O -swift-version 5 -parse-as-library src/macos/ig_capture.swift -o src/macos/ig_capture \
     -framework ScreenCaptureKit -framework AVFoundation -framework Vision \
     -framework CoreImage -framework AppKit -framework ApplicationServices
   ```
2. Выдай терминалу право **Screen & System Audio Recording** в *System Settings → Privacy & Security*.
3. В Chrome включи: **View → Developer → Allow JavaScript from Apple Events** *(нужно отдельно для каждого профиля Chrome, если у тебя их несколько)*.
4. В Chrome добавь `https://www.instagram.com` в **Allowed to play sound** (`chrome://settings/content/sound`).

#### Вариант B — **Windows / Linux (или macOS через CDP)**
1. Запусти Chrome с портом отладки (на отдельном профиле!):
   - **Windows (PowerShell):**
     ```powershell
     & "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="$env:USERPROFILE\.chrome-reels"
     ```
   - **Linux:**
     ```bash
     google-chrome --remote-debugging-port=9222 --user-data-dir="$HOME/.chrome-reels"
     ```
   - **macOS:**
     ```bash
     "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 --user-data-dir="$HOME/.chrome-reels"
     ```
2. Залогинься вручную в свой **не основной** аккаунт Instagram в этом окне Chrome и разреши звук для `https://www.instagram.com` (`chrome://settings/content/sound`).
3. В `config.yaml` укажи `backend: cdp`.

### 4. Проверь окружение
```bash
python3 src/setup_check.py
```

### 5. Запусти сбор и анализ

Ручной запуск сбора:
```bash
# macOS (нативный режим, по умолчанию)
python3 src/collector.py --account en --batch 20

# Windows / Linux (через CDP)
python3 src/collector.py --backend cdp --account en --batch 20
```

После сбора в `buffer/ready/` появятся пары `.mp4` + `.json`.
Чтобы ИИ-агент (`agy` / `/goal` / любой мультимодальный агент) **сам** собрал, посмотрел и послушал каждое видео, заполнил `output/ideas.xlsx`, удалил временные `.mp4` и обновил аналитику — используй готовый промпт из [prompts/NIGHT_TASK.md](prompts/NIGHT_TASK.md).

---

## Полезные команды

```bash
# Статистика базы и буфера
python3 src/db.py stats

# Список готовых клипов, ожидающих анализа
python3 src/db.py list-ready

# Пересобрать Excel вручную
python3 src/db.py export-xlsx

# Пересобрать аналитику и тренды (output/analytics.md)
python3 src/analytics.py
```

---

## Безопасность аккаунта (важно!)

- **Не используй основной аккаунт** блогера — заведи отдельный аккаунт только для ресёрча.
- Не ставь слишком маленькие паузы между роликами.
- Не запускай два окна `ScreenCaptureKit` одновременно на одном Chrome на macOS — чередуй аккаунты по очереди (например, пачка RU → пауза → пачка EN).
- Если Instagram покажет капчу, проверку или экран входа — скрипт **сразу остановится** и вернёт вкладку на главную. Не пытайся обходить проверки.

---

## Структура проекта

```text
reels-research-agent/
├── config.example.yaml       # Шаблон настроек (скопируй в config.yaml)
├── criteria.example.md       # Шаблон критериев и ЦА (скопируй в criteria.md)
├── requirements.txt          # Python-зависимости
├── prompts/
│   ├── analyze_clip.md       # Промпт для ИИ-анализатора одного Reel
│   └── NIGHT_TASK.md         # Готовый промпт для автономного запуска
├── src/
│   ├── collector.py          # Кроссплатформенный сборщик (macOS native + Win/Linux CDP)
│   ├── db.py                 # Хранилище: JSONL + CSV + Excel (ideas.xlsx) + MD
│   ├── analytics.py          # Автообновляемая аналитика + детектор трендов
│   ├── setup_check.py        # Проверка зависимостей и настроек
│   └── macos/
│       └── ig_capture.swift  # Нативный захват окна Chrome + звука + Vision OCR для macOS
├── buffer/                   # Временные файлы (очищаются после анализа)
├── state/                    # Дедупликация и статус
└── output/                   # ideas.xlsx, ideas.csv, ideas.md, analytics.md
```

## Лицензия

MIT — используй и дорабатывай свободно.
