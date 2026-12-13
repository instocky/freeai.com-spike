"""CLI: `freeai-spike probe` and `freeai-spike bench`."""

import json
from datetime import datetime
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from freeai_spike.bench import EFFORTS, SUITES, TARGET_MODELS, run_bench
from freeai_spike.client import FreeAIClient
from freeai_spike.config import Settings

app = typer.Typer(help="FreeAI spike: probe + bench of the free OpenAI-compatible API")
console = Console()


def _client() -> FreeAIClient:
    s = Settings()
    return FreeAIClient(s.require_key(), s.base_url, s.timeout_s)


@app.command()
def probe(model: str = "muse-ember-1.1") -> None:
    """List models, check target routes exist, one smoke request per route."""
    with _client() as c:
        models = c.list_models()
        console.print(f"[bold]{len(models)}[/bold] models available")
        table = Table(title="Target routes")
        table.add_column("route / model")
        table.add_column("in /models")
        table.add_column("smoke")
        table.add_column("latency, s")
        table.add_column("returned model")
        for m in TARGET_MODELS:
            res = c.chat(m, "Ответь одним словом: ping ok?", effort=None, max_tokens=64)
            table.add_row(
                m,
                "yes" if m in models else "—",
                "ok" if res.ok else f"FAIL: {res.error[:120]}",
                f"{res.latency_s:.1f}",
                res.returned_model,
            )
        console.print(table)

        # reasoning.effort acceptance on the concrete model (single shot; bench is the proof)
        for effort in ("low", "max"):
            res = c.chat(model, "Ответь одним числом: 123 * 457", effort=effort, max_tokens=256)
            status = f"ok content={res.content.strip()[:60]!r}" if res.ok else f"FAIL {res.error[:200]}"
            console.print(f"{model} effort={effort}: {status} ({res.latency_s:.1f}s)")


@app.command()
def bench(
    model: str = "muse-ember-1.1",
    efforts: str = ",".join(EFFORTS),
    suite: str = typer.Option(
        "programming", help=f"task suite: {', '.join(SUITES)}, leetcode"
    ),
    limit: int = typer.Option(0, help="0 = all tasks in suite"),
    tasks: str = typer.Option("", help="comma task ids, e.g. 5,14,17 (overrides --limit)"),
    max_tokens: int = typer.Option(4096, help="max_tokens per request (reasoning included)"),
    out_dir: Path = Path("results"),
) -> None:
    """Run tasks x efforts; write JSONL + Markdown report, print go/no-go."""
    task_ids = [int(t) for t in tasks.split(",") if t.strip()] if tasks else None
    effort_list = [e.strip() for e in efforts.split(",") if e.strip()]
    bad = [e for e in effort_list if e not in EFFORTS]
    if bad:
        raise typer.BadParameter(f"unknown efforts: {bad}, allowed: {EFFORTS}")
    if suite not in SUITES and suite != "leetcode":
        raise typer.BadParameter(f"unknown suite: {suite}, allowed: {[*SUITES, 'leetcode']}")

    with _client() as c:
        rows, summaries, (verdict, reasons) = run_bench(
            c, model, effort_list, limit=limit or None, task_ids=task_ids, suite=suite,
            max_tokens=max_tokens,
        )

    table = Table(title=f"Bench[{suite}]: {model}")
    for col in ("effort", "n", "ok", "passed", "p50 s", "p95 s", "compl.tok", "reason.tok"):
        table.add_column(col)
    for s in summaries:
        table.add_row(
            s.effort, str(s.n), f"{s.ok} ({s.success_rate:.0%})",
            f"{s.passed} ({s.pass_rate:.0%})", str(s.latency_p50_s),
            str(s.latency_p95_s), str(s.completion_tokens_avg), str(s.reasoning_tokens_avg),
        )
    console.print(table)
    console.print(f"[bold]Verdict: {verdict}[/bold]")
    for r in reasons:
        console.print(f"  - {r}")

    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_model = model.replace("/", "_")
    jsonl_path = out_dir / f"bench-{safe_model}-{stamp}.jsonl"
    md_path = out_dir / f"bench-{safe_model}-{stamp}.md"
    jsonl_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8"
    )
    mismatches = sum(1 for r in rows if r.get("model_mismatch"))
    retried = sum(1 for r in rows if r.get("attempts", 1) > 1)
    lines = [
        f"# FreeAI bench [{suite}] — {model} — {stamp}",
        "",
        f"**Verdict: {verdict}**",
        "",
        *[f"- {r}" for r in reasons],
        f"- model_mismatch after retries: {mismatches}/{len(rows)} (retried rows: {retried})",
        f"- max_tokens={max_tokens}",
        "",
        "| effort | n | ok | passed | p50 s | p95 s | completion tok avg | reasoning tok avg |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
        *(
            f"| {s.effort} | {s.n} | {s.ok} ({s.success_rate:.0%}) | {s.passed} ({s.pass_rate:.0%}) "
            f"| {s.latency_p50_s} | {s.latency_p95_s} | {s.completion_tokens_avg} | {s.reasoning_tokens_avg} |"
            for s in summaries
        ),
        "",
        "Raw rows: " + jsonl_path.name,
        "Не забудь глазами проверить JSONL: рекламные вставки, смену returned_model на auto-роутах, ошибки effort.",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    console.print(f"report: {md_path}  raw: {jsonl_path}")


if __name__ == "__main__":
    app()
