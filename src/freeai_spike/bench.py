"""Bench: same tasks x reasoning.effort levels -> latency / pass-rate / verdict."""

import math
import statistics
from dataclasses import asdict, dataclass

from freeai_spike.client import ChatResult, FreeAIClient

EFFORTS = ["low", "medium", "high", "max"]
TARGET_MODELS = [
    "muse-ember-1.1",
    "auto/coding:free",
    "auto/fast:free",
    "auto/reasoning:free",
]

# (prompt, expected substrings, all must appear case-insensitively)
TASKS: list[tuple[str, list[str]]] = [
    ("Ответь только числом: 37 * 48 + 214", ["1990"]),
    ("Ответь только числом: сумма целых чисел от 1 до 100", ["5050"]),
    ("Ответь только числом: 2 в степени 15", ["32768"]),
    ("Сколько букв в слове 'параллелепипед'? Ответь только числом.", ["14"]),
    ("Продолжи ряд одним числом: 2, 6, 12, 20, 30, ...", ["42"]),
    ("Напиши Python-функцию is_prime(n), возвращающую True для простых. Только код.", ["def is_prime"]),
    ("Напиши Python-функцию fib(n) с мемоизацией. Только код.", ["def fib"]),
    ("Объясни в 2 предложениях, чем deadlock отличается от livelock.", ["deadlock", "livelock"]),
    ("Переведи на английский: 'деплой завершён успешно'. Только перевод.", ["deploy"]),
    ("Если все A суть B, а все B суть C, верно ли, что все A суть C? Ответь да/нет и почему одной фразой.", ["да"]),
    ("Реши: поезд едет 80 км/ч 2.5 часа, потом 60 км/ч 1 час. Сколько км всего? Только число.", ["260"]),
    ("What is the capital of Australia? Answer with one word in English.", ["canberra"]),
    ("Что выведет Python: print(len('FreeAI'))? Ответь одним числом.", ["6"]),
    ("Цикл: for i in range(5): print(i). Назови последнее выведенное число.", ["4"]),
    ("Классифицируй тональность фразы 'отличный сервис, всё сломалось в первый день' одним словом: позитив/негатив/смешанный.", ["смешанн"]),
    ("Придумай имя таблицы БД для хранения заказов пользователей и 3 её колонки SQL одной строкой CREATE TABLE.", ["create table"]),
    ("Сколько будет 15% от 840? Только число.", ["126"]),
    ("В коробке 3 красных и 5 синих шаров. Вероятность синего дробью через слэш, вида 5/8. Только дробь.", ["5/8"]),
    ("Напиши regex на email одной строкой.", ["@", "."]),
    ("Три друга: А старше Б, Б старше В. Кто младший? Ответь именем.", ["в"]),
]


def score(result: ChatResult, expected: list[str]) -> bool:
    if not result.ok:
        return False
    text = result.content.lower()
    return all(e.lower() in text for e in expected)


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    rank = q / 100 * (len(s) - 1)
    lo, hi = math.floor(rank), math.ceil(rank)
    if lo == hi:
        return s[int(rank)]
    return s[lo] + (s[hi] - s[lo]) * (rank - lo)


@dataclass
class EffortSummary:
    effort: str
    n: int
    ok: int
    passed: int
    latency_p50_s: float
    latency_p95_s: float
    completion_tokens_avg: float
    reasoning_tokens_avg: float = 0.0

    @property
    def success_rate(self) -> float:
        return self.ok / self.n if self.n else 0.0

    @property
    def pass_rate(self) -> float:
        return self.passed / self.n if self.n else 0.0


def summarize(rows: list[dict]) -> list[EffortSummary]:
    out = []
    for effort in sorted({r["effort"] or "none" for r in rows}):
        grp = [r for r in rows if (r["effort"] or "none") == effort]
        lat = [r["latency_s"] for r in grp]
        toks = [r["completion_tokens"] for r in grp if r["completion_tokens"] is not None]
        rtoks = [r["reasoning_tokens"] for r in grp if r.get("reasoning_tokens") is not None]
        out.append(
            EffortSummary(
                effort=effort,
                n=len(grp),
                ok=sum(r["ok"] for r in grp),
                passed=sum(r["passed"] for r in grp),
                latency_p50_s=round(statistics.median(lat), 2) if lat else 0.0,
                latency_p95_s=round(percentile(lat, 95), 2),
                completion_tokens_avg=round(statistics.mean(toks), 1) if toks else 0.0,
                reasoning_tokens_avg=round(statistics.mean(rtoks), 1) if rtoks else 0.0,
            )
        )
    return out


def verdict(summaries: list[EffortSummary], rows: list[dict]) -> tuple[str, list[str]]:
    """Go/no-go per spike criteria; reasons are printed verbatim in the report."""
    reasons: list[str] = []
    total_ok = sum(s.ok for s in summaries)
    total = sum(s.n for s in summaries)
    success = total_ok / total if total else 0.0
    p95 = max((s.latency_p95_s for s in summaries), default=0.0)
    effort_errors = sum(
        1 for r in rows if r["effort"] and not r["ok"] and "HTTP 4" in r["error"]
    )

    # Effort has an observable effect if max burns clearly more *reasoning*
    # tokens (usage.completion_tokens_details.reasoning_tokens) than low.
    by = {s.effort: s for s in summaries}
    effort_effect = False
    if "low" in by and "max" in by and by["low"].reasoning_tokens_avg:
        effort_effect = (
            by["max"].reasoning_tokens_avg > 1.2 * by["low"].reasoning_tokens_avg
            or by["max"].pass_rate > by["low"].pass_rate
        )

    reasons.append(f"success_rate={success:.0%} (need >=95%)")
    reasons.append(f"max p95={p95:.1f}s (need <30s)")
    reasons.append(f"effort 4xx errors={effort_errors} (need 0)")
    reasons.append(f"effort_effect={'yes' if effort_effect else 'NOT OBSERVED'}")

    go = success >= 0.95 and p95 < 30 and effort_errors == 0
    return ("GO" if go else "NO-GO"), reasons


def run_bench(
    client: FreeAIClient,
    model: str,
    efforts: list[str],
    limit: int | None = None,
    task_ids: list[int] | None = None,
) -> tuple[list[dict], list[EffortSummary], tuple[str, list[str]]]:
    if task_ids is not None:
        indexed = [(i, TASKS[i]) for i in task_ids]
    else:
        indexed = list(enumerate(TASKS[:limit] if limit else TASKS))
    rows: list[dict] = []
    for effort in efforts:
        for i, (prompt, expected) in indexed:
            res = client.chat(model, prompt, effort=effort)
            rows.append(
                {
                    **asdict(res),
                    "raw": None,  # keep JSONL/report small; full payload not needed
                    "task": i,
                    "expected": expected,
                    "passed": score(res, expected),
                }
            )
    summaries = summarize(rows)
    return rows, summaries, verdict(summaries, rows)
