import json

import httpx

from freeai_spike.bench import (
    LEETCODE_TASKS,
    PROGRAMMING_TASKS,
    SUITES,
    TASKS,
    extract_code,
    percentile,
    run_bench,
    score,
    score_leetcode,
    summarize,
    verdict,
)
from freeai_spike.client import ChatResult, FreeAIClient
from freeai_spike.config import Settings


def _res(ok=True, content="", latency=1.0, effort=None, error="", toks=10):
    return ChatResult(
        ok=ok, model="m", effort=effort, latency_s=latency, content=content,
        completion_tokens=toks, error=error,
    )


def test_percentile():
    assert percentile([], 95) == 0.0
    assert percentile([1.0], 95) == 1.0
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert abs(percentile([1, 2, 3, 4], 95) - 3.85) < 1e-9


def test_score():
    assert score(_res(content="Ответ: 1990"), ["1990"])
    assert score(_res(content="DEF is_prime"), ["def is_prime"])
    assert not score(_res(content="нет"), ["1990"])
    assert not score(_res(ok=False, content="1990", error="HTTP 500"), ["1990"])


def test_summarize_and_verdict_no_go_on_errors():
    rows = [
        {"effort": "low", "ok": False, "passed": False, "latency_s": 40.0,
         "completion_tokens": None, "error": "HTTP 400: bad effort"},
        {"effort": "low", "ok": True, "passed": True, "latency_s": 1.0,
         "completion_tokens": 10, "error": ""},
    ]
    summaries = summarize(rows)
    assert summaries[0].success_rate == 0.5
    v, reasons = verdict(summaries, rows)
    assert v == "NO-GO"
    assert any("effort 4xx" in r for r in reasons)


def test_settings_reads_freeai_prefixed_env(monkeypatch):
    monkeypatch.setenv("FREEAI_API_KEY", "test-key-123")
    monkeypatch.setenv("FREEAI_BASE_URL", "https://example.test/v1")
    s = Settings(_env_file=None)
    assert s.api_key == "test-key-123"
    assert s.base_url == "https://example.test/v1"


def test_leetcode_scoring_executes_code():
    task = LEETCODE_TASKS[0]  # lengthOfLongestSubstring
    good = _res(
        content=(
            "```python\ndef lengthOfLongestSubstring(s):\n"
            "    seen, start, best = set(), 0, 0\n"
            "    for i, ch in enumerate(s):\n"
            "        while ch in seen:\n"
            "            seen.remove(s[start]); start += 1\n"
            "        seen.add(ch); best = max(best, i - start + 1)\n"
            "    return best\n```"
        )
    )
    assert score_leetcode(good, task)
    assert not score_leetcode(_res(content="def lengthOfLongestSubstring(s):\n    return 1"), task)
    assert not score_leetcode(_res(content="no code here"), task)
    assert extract_code("text ```python\nx=1\n``` tail") == "x=1"


def test_leetcode_palindrome_accepts_any_valid():
    task = next(t for t in LEETCODE_TASKS if t["check"] == "palindrome_len")
    code = "def longestPalindrome(s):\n    return s[:3] if len(s) >= 3 else s[:1]\n"
    # 'babad' -> 'bab' ok (len3 palindrome); 'cbbd' -> 'cbb' len3 != 2 -> fail overall
    assert not score_leetcode(_res(content=code), task)


def test_tasks_count():
    assert len(TASKS) == 20
    assert len(PROGRAMMING_TASKS) == 20
    assert len(LEETCODE_TASKS) == 5
    assert all(t["tests"] and t["func"] for t in LEETCODE_TASKS)
    assert SUITES["mixed"] is TASKS and SUITES["programming"] is PROGRAMMING_TASKS
    assert all(expected for _, expected in PROGRAMMING_TASKS)


def test_client_sends_reasoning_and_parses_usage():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "muse-ember-1.1",
                "choices": [{"message": {"content": "1990"}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 5,
                    "completion_tokens": 7,
                    "completion_tokens_details": {"reasoning_tokens": 3},
                },
            },
        )

    client = FreeAIClient("test-key", transport=httpx.MockTransport(handler))
    res = client.chat("muse-ember-1.1", "37*48+214", effort="high")
    client.close()
    assert seen["body"]["reasoning"] == {"effort": "high"}
    assert res.ok and res.content == "1990" and res.completion_tokens == 7
    assert res.reasoning_tokens == 3 and res.finish_reason == "stop"


def _mock_returning(models: list[str], calls: list[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        m = models[min(len(calls), len(models) - 1)]
        calls.append(m)
        return httpx.Response(
            200,
            json={
                "model": m,
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        )

    return handler


def test_model_mismatch_retries_then_succeeds():
    calls: list[str] = []
    sleeps: list[float] = []
    client = FreeAIClient(
        "k",
        transport=httpx.MockTransport(
            _mock_returning(["nemotron-3.5-lightning-free", "muse-ember-1.1"], calls)
        ),
        sleep_fn=sleeps.append,
    )
    res = client.chat("muse-ember-1.1", "hi", retry_delay_s=10.0)
    client.close()
    assert res.returned_model == "muse-ember-1.1"
    assert res.attempts == 2 and not res.model_mismatch
    assert sleeps == [10.0] and len(calls) == 2


def test_model_mismatch_exhausts_retries():
    calls: list[str] = []
    sleeps: list[float] = []
    client = FreeAIClient(
        "k",
        transport=httpx.MockTransport(_mock_returning(["other-model"], calls)),
        sleep_fn=sleeps.append,
    )
    res = client.chat("muse-ember-1.1", "hi", retry_delay_s=10.0)
    client.close()
    assert res.attempts == 4  # 1 initial + 3 retries
    assert res.model_mismatch and res.returned_model == "other-model"
    assert sleeps == [10.0, 10.0, 10.0]


def test_auto_route_not_retried_on_resolved_model():
    calls: list[str] = []
    sleeps: list[float] = []
    client = FreeAIClient(
        "k",
        transport=httpx.MockTransport(_mock_returning(["muse-ember-1.1"], calls)),
        sleep_fn=sleeps.append,
    )
    res = client.chat("auto/coding:free", "hi")
    client.close()
    assert res.attempts == 1 and not res.model_mismatch and sleeps == []


def test_run_bench_with_mock_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "m",
                "choices": [{"message": {"content": "1990 def is_prime"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        )

    client = FreeAIClient("k", transport=httpx.MockTransport(handler))
    rows, summaries, _ = run_bench(client, "m", ["low"], limit=2)
    client.close()
    assert len(rows) == 2 and summaries[0].n == 2 and summaries[0].passed == 1


def test_run_bench_forwards_max_tokens():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "m",
                "choices": [{"message": {"content": "1990"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        )

    client = FreeAIClient("k", transport=httpx.MockTransport(handler))
    run_bench(client, "m", ["low"], limit=1, max_tokens=8192)
    client.close()
    assert seen["body"]["max_tokens"] == 8192
