"""Bench: same tasks x reasoning.effort levels -> latency / pass-rate / verdict."""

import copy
import math
import re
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

# Programming suite: code/SQL/tooling tasks, scored by required substrings.
# Prompts name the required construct explicitly where scoring checks it.
PROGRAMMING_TASKS: list[tuple[str, list[str]]] = [
    ("Напиши Python-функцию is_prime(n), возвращающую True для простых. Только код.", ["def is_prime"]),
    (
        "Напиши Python-функцию fib(n) через functools.lru_cache. Только код.",
        ["def fib", "lru_cache"],
    ),
    (
        "Напиши Python-функцию two_sum(nums, target): индексы двух чисел, дающих target, через словарь. Только код.",
        ["def two_sum"],
    ),
    ("Напиши Python binary_search(sorted_list, x) с возвратом индекса или -1. Только код.", ["def binary_search"]),
    ("Напиши Python-функцию flatten(nested): плоский список из вложенного списка любой глубины, без библиотек. Только код.", ["def flatten"]),
    ("Напиши Python merge_sort(arr) рекурсивно. Только код.", ["def merge_sort"]),
    ("Напиши Python-функцию is_palindrome(s), игнорируя регистр. Только код.", ["def is_palindrome"]),
    (
        "Напиши Python-функцию fizzbuzz(n): список от 1 до n, Fizz/Buzz/FizzBuzz. Только код.",
        ["def fizzbuzz"],
    ),
    (
        "Напиши Python-декоратор retry(times=3) с повторением при исключении. Только код.",
        ["def retry", "except"],
    ),
    (
        "Напиши async def fetch_urls(urls), параллельно собирающий ответы через asyncio.gather. Только код.",
        ["async def fetch_urls", "gather"],
    ),
    (
        "Напиши pytest-тесты для is_prime: как минимум 3 assert на простые и составные числа. Только код.",
        ["def test_", "assert"],
    ),
    ("Напиши функцию debounce(fn, ms) на JavaScript. Только код.", ["debounce"]),
    (
        "SQL одной строкой: топ-5 клиентов по сумме заказов из orders(customer_id, amount).",
        ["group by", "order by", "limit 5"],
    ),
    (
        "SQL одной строкой CREATE TABLE orders с колонками id, customer_id, amount, created_at.",
        ["create table"],
    ),
    ("Напиши regex на email одной строкой.", ["@", "."]),
    ("Команда git: отменить последний коммит, сохранив изменения в индексе. Только команда.", ["git reset --soft"]),
    (
        "Dockerfile для Python+FastAPI приложения app.py на порту 8000, 3-4 строки.",
        ["from python", "8000"],
    ),
    (
        "Что не так в def f(x=[]): x.append(1); return x при повторных вызовах? Две фразы: причина и фикс через дефолт.",
        ["none"],
    ),
    ("Средняя сложность quicksort в Big O. Только обозначение.", ["n log n"]),
    ("Объясни в 2 предложениях, чем deadlock отличается от livelock.", ["deadlock", "livelock"]),
]

SUITES: dict[str, list[tuple[str, list[str]]]] = {
    "mixed": TASKS,
    "programming": PROGRAMMING_TASKS,
}

# LeetCode medium suite: scored by executing the returned code on tests,
# not by substrings. `check`: eq | anagram_groups | palindrome_len.
LEETCODE_TASKS: list[dict] = [
    {
        "title": "3. Longest Substring Without Repeating Characters",
        "prompt": (
            "Реши задачу LeetCode 3 (Medium) на Python. Напиши только код функции "
            "lengthOfLongestSubstring(s: str) -> int: длина максимальной подстроки без повторяющихся символов. "
            "Без ввода-вывода и без класса Solution."
        ),
        "func": "lengthOfLongestSubstring",
        "check": "eq",
        "tests": [(("abcabcbb",), 3), (("bbbbb",), 1), (("pwwkew",), 3), (("",), 0)],
    },
    {
        "title": "49. Group Anagrams",
        "prompt": (
            "Реши задачу LeetCode 49 (Medium) на Python. Напиши только код функции "
            "groupAnagrams(strs: list[str]) -> list[list[str]]: группировка анаграмм. "
            "Без ввода-вывода и без класса Solution."
        ),
        "func": "groupAnagrams",
        "check": "anagram_groups",
        "tests": [
            ((["eat", "tea", "tan", "ate", "nat", "bat"],), [["eat", "tea", "ate"], ["tan", "nat"], ["bat"]]),
            (([],), []),
            ((["a"],), [["a"]]),
        ],
    },
    {
        "title": "322. Coin Change",
        "prompt": (
            "Реши задачу LeetCode 322 (Medium) на Python. Напиши только код функции "
            "coinChange(coins: list[int], amount: int) -> int: минимум монет, -1 если невозможно. "
            "Без ввода-вывода и без класса Solution."
        ),
        "func": "coinChange",
        "check": "eq",
        "tests": [(([1, 2, 5], 11), 3), (([2], 3), -1), (([1], 0), 0)],
    },
    {
        "title": "200. Number of Islands",
        "prompt": (
            "Реши задачу LeetCode 200 (Medium) на Python. Напиши только код функции "
            "numIslands(grid: list[list[str]]) -> int: число островов '1' (4-связность). "
            "Без ввода-вывода и без класса Solution. Сетку не порти безвозвратно — тесты копируют вход."
        ),
        "func": "numIslands",
        "check": "eq",
        "tests": [
            (([["1", "1", "1", "0", "0"], ["1", "1", "0", "0", "0"], ["1", "1", "0", "0", "0"],
               ["0", "0", "0", "1", "1"]],), 2),  # left blob + bottom-right = 2 islands
            (([["1", "1", "0", "0", "0"], ["1", "1", "0", "0", "0"], ["0", "0", "1", "0", "0"],
               ["0", "0", "0", "1", "1"]],), 3),
            (([["0", "0"], ["0", "0"]],), 0),
        ],
    },
    {
        "title": "5. Longest Palindromic Substring",
        "prompt": (
            "Реши задачу LeetCode 5 (Medium) на Python. Напиши только код функции "
            "longestPalindrome(s: str) -> str: самая длинная палиндромная подстрока. "
            "Без ввода-вывода и без класса Solution."
        ),
        "func": "longestPalindrome",
        "check": "palindrome_len",
        "tests": [(("babad",), 3), (("cbbd",), 2), (("a",), 1), (("ac",), 1)],
    },
]


def score(result: ChatResult, expected: list[str]) -> bool:
    if not result.ok:
        return False
    text = result.content.lower()
    return all(e.lower() in text for e in expected)


def extract_code(content: str) -> str:
    """First fenced block if present, else the raw text."""
    m = re.search(r"```(?:python)?\s*(.*?)```", content, re.DOTALL | re.IGNORECASE)
    return (m.group(1) if m else content).strip()


def _check_one(kind: str, got: object, args: tuple, expected: object) -> bool:
    if kind == "eq":
        return got == expected
    if kind == "anagram_groups":
        try:
            return sorted(sorted(g) for g in got) == sorted(sorted(g) for g in expected)  # type: ignore[arg-type]
        except TypeError:
            return False
    if kind == "palindrome_len":
        return (
            isinstance(got, str)
            and len(got) == expected
            and got == got[::-1]
            and got in args[0]
        )
    return False


def score_leetcode(result: ChatResult, task: dict) -> bool:
    """Execute the model's function on the task's tests (local spike only:
    model code runs unsandboxed on this machine, inputs are tiny)."""
    if not result.ok:
        return False
    code = extract_code(result.content)
    if "def " not in code:
        return False
    ns: dict = {}
    try:
        exec(code, {}, ns)  # noqa: S102 - intentional, see docstring
        fn = ns[task["func"]]
        return all(
            _check_one(task["check"], fn(*copy.deepcopy(args)), args, expected)
            for args, expected in task["tests"]
        )
    except Exception:  # noqa: BLE001 - any model-code failure = task failed
        return False


def score_task(result: ChatResult, item: tuple | dict) -> bool:
    if isinstance(item, dict):
        return score_leetcode(result, item)
    return score(result, item[1])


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
    suite: str = "mixed",
    max_tokens: int = 4096,
) -> tuple[list[dict], list[EffortSummary], tuple[str, list[str]]]:
    pool: list = LEETCODE_TASKS if suite == "leetcode" else SUITES[suite]
    if task_ids is not None:
        indexed = [(i, pool[i]) for i in task_ids]
    else:
        indexed = list(enumerate(pool[:limit] if limit else pool))
    rows: list[dict] = []
    for effort in efforts:
        for i, item in indexed:
            prompt = item["prompt"] if isinstance(item, dict) else item[0]
            expected = item["title"] if isinstance(item, dict) else item[1]
            res = client.chat(model, prompt, effort=effort, max_tokens=max_tokens)
            rows.append(
                {
                    **asdict(res),
                    "raw": None,  # keep JSONL/report small; full payload not needed
                    "task": i,
                    "expected": expected,
                    "passed": score_task(res, item),
                }
            )
    summaries = summarize(rows)
    return rows, summaries, verdict(summaries, rows)
