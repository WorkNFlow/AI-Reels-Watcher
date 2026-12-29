# Шаблон промпта для анализа одного Reel

Используй этот шаблон для запуска **свежего** субагента на каждый ролик, чтобы контекст не раздувался.

---

## Инструкция

1. Прочитай `criteria.md`.
2. Посмотри **и послушай** переданный файл `.mp4` (`frames` + `audio`).
3. Проверь:
   - Совпадает ли язык ролика с `account` (`ru` → русский, `en` → английский). Если нет — `passed: false`, `reason: "wrong_language"`.
   - Лайки `> min_likes` (см. цифры справа в кадре и в `config.yaml`).
   - Есть ли на экране капча/предупреждение/экран входа (`alert_detected`).
4. Оцени ролик по правилам в `criteria.md` и верни **ТОЛЬКО** валидный JSON:

```json
{
  "passed": true,
  "score": 8,
  "account": "en",
  "title": "Понятное название, сформулированное тобой (НЕ сырой caption)",
  "url": "...",
  "views": null,
  "likes": 18400,
  "comments": 285,
  "shares": 4429,
  "saves": null,
  "niche": "tech",
  "format": "обучающее",
  "visual_style": "yapping (по сценарию / плотный монтаж + оверлеи) | yapping (сырой на телефон / эмоции) | b-roll с текстом | green screen | split screen | челлендж | screen-share разбор | talking head + data-viz | talking head (минимализм)",
  "why": "Почему выбрал это видео (1-2 предложения)",
  "adaptation": "Идеи и темы роликов под твой аккаунт (не хуки!)",
  "alert_detected": false,
  "alert_reason": null
}
```

5. Сохрани результат через:
   ```bash
   python3 src/db.py save-idea --json '<JSON>'
   python3 src/db.py mark-seen --key "ig:<URL_WITHOUT_QUERY>" --status analyzed_passed --url "<URL>"
   ```
   и **сразу удали** временные `.mp4` и `.json`:
   ```bash
   python3 src/db.py cleanup-clip --path <mp4> --path <json>
   ```
