"""Thin httpx client for the OpenAI-compatible FreeAI endpoint.

Raw httpx (not the OpenAI SDK) on purpose: the spike must be able to send
`reasoning: {effort: ...}` verbatim and observe whether the proxy accepts,
ignores, or rejects it — the SDK would silently drop unknown fields.
"""

import time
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
    raw: dict = field(default_factory=dict)


class FreeAIClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = "https://www.freeai.com/api/v1",
        timeout_s: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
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
