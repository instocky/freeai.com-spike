"""Thin httpx client for the OpenAI-compatible FreeAI endpoint.

Raw httpx (not the OpenAI SDK) on purpose: the spike must be able to send
`reasoning: {effort: ...}` verbatim and observe whether the proxy accepts,
ignores, or rejects it — the SDK would silently drop unknown fields.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Self

import httpx


@dataclass
class ChatResult:
    ok: bool
    model: str
    effort: str | None
    latency_s: float
    content: str = ""
    returned_model: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    finish_reason: str = ""
    error: str = ""
    attempts: int = 1
    model_mismatch: bool = False
    raw: dict = field(default_factory=dict)


class FreeAIClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = "https://www.freeai.com/api/v1",
        timeout_s: float = 120.0,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._sleep = sleep_fn
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def list_models(self) -> list[str]:
        resp = self._http.get("/models")
        resp.raise_for_status()
        return [m["id"] for m in resp.json().get("data", [])]

    def chat(
        self,
        model: str,
        prompt: str,
        effort: str | None = None,
        max_tokens: int = 4096,
        model_retries: int = 3,
        retry_delay_s: float = 10.0,
    ) -> ChatResult:
        """Chat with exact-model guard.

        FreeAI may silently substitute another model (observed: requested
        `muse-ember-1.1`, got `nemotron-3.5-lightning-free`). If the returned
        `model` differs from the requested concrete model, wait
        `retry_delay_s` and retry, up to `model_retries` additional attempts.
        `auto/*` routes are exempt: they legitimately resolve to a concrete
        model whose name differs from the route. On exhaustion the last
        result is returned with `model_mismatch=True` (visible in reports).
        """
        exact = not model.startswith("auto/")
        result = self._chat_once(model, prompt, effort, max_tokens)
        attempts = 1
        while (
            exact
            and result.ok
            and result.returned_model
            and result.returned_model != model
            and attempts <= model_retries
        ):
            self._sleep(retry_delay_s)
            result = self._chat_once(model, prompt, effort, max_tokens)
            attempts += 1
        result.attempts = attempts
        result.model_mismatch = bool(
            exact and result.returned_model and result.returned_model != model
        )
        return result

    def _chat_once(
        self,
        model: str,
        prompt: str,
        effort: str | None = None,
        max_tokens: int = 4096,
    ) -> ChatResult:
        body: dict = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
        }
        if effort is not None:
            body["reasoning"] = {"effort": effort}

        t0 = time.perf_counter()
        try:
            resp = self._http.post("/chat/completions", json=body)
            latency = time.perf_counter() - t0
            if resp.status_code != 200:
                return ChatResult(
                    ok=False, model=model, effort=effort, latency_s=latency,
                    error=f"HTTP {resp.status_code}: {resp.text[:500]}",
                )
            data = resp.json()
        except httpx.HTTPError as e:  # timeouts, connect errors — recorded, not raised
            return ChatResult(
                ok=False, model=model, effort=effort,
                latency_s=time.perf_counter() - t0, error=f"{type(e).__name__}: {e}",
            )

        usage = data.get("usage") or {}
        details = usage.get("completion_tokens_details") or {}
        content = ""
        finish_reason = ""
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"] or ""
            finish_reason = choice.get("finish_reason") or ""
        except (KeyError, IndexError, TypeError, AttributeError):
            pass
        return ChatResult(
            ok=True, model=model, effort=effort, latency_s=latency, content=content,
            returned_model=data.get("model", ""),
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            reasoning_tokens=details.get("reasoning_tokens"),
            finish_reason=finish_reason,
            raw=data,
        )
