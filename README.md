# freeai-spike

Проверка FreeAI (`https://www.freeai.com/api/v1`, OpenAI-compatible) как бесплатного LLM-провайдера: доступность моделей, поддержка `reasoning.effort`, latency, стабильность, рекламные вставки.

Python-профиль: `cli` (см. `CONVENTIONS-python.md`). Сырой `httpx`, а не OpenAI SDK — чтобы `reasoning: {effort}` уходил дословно и было видно, принимает/игнорирует/отклоняет его прокси.

## Запуск

```powershell
uv sync
Copy-Item .env.example .env   # вписать FREEAI_API_KEY, .env в git не попадает
uv run freeai-spike probe     # список моделей + smoke по целевым роутам + effort low/max
uv run freeai-spike bench --limit 5            # быстрый прогон: 5 задач x 4 effort
uv run freeai-spike bench                      # полный: 20 программных задач x low/medium/high/max
uv run freeai-spike bench --suite mixed        # старый смешанный сет (арифметика/факты/код)
uv run freeai-spike bench --model auto/coding:free --efforts low,high
```

`bench` пишет в `results/`: Markdown-отчёт с вердиктом и JSONL со всеми ответами (сырой `content` — для ручной проверки рекламы/смены модели).

## Критерии go/no-go

- GO: success ≥95%, p95 <30 c, нет 4xx на `reasoning.effort`.
- Отдельно смотрим `effort_effect`: растёт ли на `max` vs `low` completion tokens / latency / pass-rate. Нет эффекта — ручка декоративная, вердикт в отчёте это покажет.

## Тесты (без сети)

```powershell
uv run pytest
uv run ruff check src tests
```
