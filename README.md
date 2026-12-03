# threads-autopost

Отложенный постинг в Threads через официальный API. GitHub Actions каждые 15 минут запускает `publish.py`, тот берёт из `queue.json` посты, у которых подошло время, и публикует их (не больше одного за запуск, чтобы не было пачек).

## Очередь: `queue.json`

```json
{
  "id": "nebo-1",
  "time": "2026-12-10T12:30:00+03:00",
  "text": "Без фильтров, бля буду",
  "images": ["IMG20261203181236.jpg", "IMG20261203181356.jpg"],
  "status": "pending"
}
```

- `time`: время с часовым поясом (`+03:00` — МСК).
- `images`: файлы из папки `media/`, от 0 до 20 штук. 0 — текстовый пост, 1 — фото, 2+ — карусель.
- После публикации скрипт сам ставит `"status": "posted"` и `post_id`. При ошибке пишет `error` и пробует ещё раз; после 3 неудач ставит `failed`.

Фото кладутся в `media/` (JPEG до 8 МБ). Репозиторий публичный, поэтому Threads забирает их по ссылке `raw.githubusercontent.com`.

## Секреты репозитория (Settings → Secrets and variables → Actions)

- `THREADS_TOKEN`: long-lived токен Threads API (права `threads_basic`, `threads_content_publish`).
- `GH_PAT` (необязательно): fine-grained токен GitHub с правом Secrets: write на этот репозиторий. Он нужен, чтобы `refresh-token.yml` сам обновлял `THREADS_TOKEN`. Без него токен придётся менять руками раз в ~60 дней.

## Проверка без публикации

```powershell
$env:DRY_RUN = "1"; python publish.py
```
