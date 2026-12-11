# SPDX-License-Identifier: AGPL-3.0-or-later
"""AI smoke test, run by hand in CI ("AI smoke test" workflow) on a Linux runner.

1. Checks every pinned download in jobs_core/ai/catalog.py against what GitHub and
   Hugging Face publish for it (size and SHA-256), without downloading the big files.
2. Downloads the Linux engine and one model with the app's own downloader (which checks
   the SHA-256), starts the engine the way the app does, and runs the AI self-test.
3. Prints the results and the speed, and writes them to the run's summary page.

Speed: while the repo is private, GitHub's free runner has only 2 processor threads and 8 GB
of memory (4 and 16 GB once the repo is public), so the times are slower than on a moderate
computer. The report prints the machine and where the time went (reading vs writing).

Usage:  python core/tools/ai_smoke.py [model-id]     (default: qwen3.5-4b)
Exit code 1 when a pin is wrong or the engine can't run; the self-test verdict itself
is reported, not enforced (it is information about the model).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time

import httpx

os.environ.setdefault("JOBS_DATA_DIR", tempfile.mkdtemp(prefix="jobs-smoke-"))

from jobs_core.ai import catalog, engine, selftest  # noqa: E402  (after JOBS_DATA_DIR is set)
from jobs_core.ai.providers import Target  # noqa: E402


def check_pins(client: httpx.Client) -> list[str]:
    problems = []
    headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"} if os.environ.get("GITHUB_TOKEN") else {}
    rel = client.get(f"https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/{catalog.ENGINE_TAG}",
                     headers=headers).json()
    if rel.get("target_commitish") != catalog.ENGINE_COMMIT:
        problems.append(f"engine release commit is {rel.get('target_commitish')}, pinned {catalog.ENGINE_COMMIT}")
    assets = {a["name"]: a for a in rel.get("assets", [])}
    for files in catalog.ENGINES.values():
        for f in files:
            a = assets.get(f.name)
            if not a:
                problems.append(f"{f.name}: not in the release")
            elif a["size"] != f.size or a.get("digest") != f"sha256:{f.sha256}":
                problems.append(f"{f.name}: GitHub says {a['size']} bytes, {a.get('digest')}")
    for m in catalog.MODELS:
        tree = client.get(f"https://huggingface.co/api/models/{m.repo}/tree/{m.revision}").json()
        entry = next((e for e in tree if e.get("path") == m.file.name), None)
        lfs = (entry or {}).get("lfs") or {}
        if not entry or lfs.get("oid") != m.file.sha256 or lfs.get("size", entry.get("size")) != m.file.size:
            problems.append(f"{m.id}: Hugging Face says {entry}")
    return problems


def machine() -> str:
    """Processor threads, real cores and memory of this (Linux) machine."""
    import glob
    siblings = set()
    for f in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/topology/thread_siblings_list"):
        try:
            siblings.add(open(f).read().strip())
        except OSError:
            pass
    mem = ""
    try:
        kb = int(next(l for l in open("/proc/meminfo") if l.startswith("MemTotal")).split()[1])
        mem = f", {kb / 1024 / 1024:.0f} GB of memory"
    except (OSError, StopIteration, ValueError):
        pass
    return f"{os.cpu_count()} processor threads, {len(siblings) or '?'} real cores{mem}"


def engine_threads() -> str:
    """The thread count llama.cpp chose, from its log."""
    import re
    try:
        log = (engine.ai_dir() / "engine.log").read_text("utf-8", "replace")
    except OSError:
        return "?"
    found = re.findall(r"n_threads = (\d+)", log)
    return found[0] if found else "?"


def speed(timings: list[dict]) -> str:
    """Where the time went, from llama.cpp's own counts per request."""
    if not timings:
        return "llama.cpp sent no timings."
    def total(key):
        return sum(float(t.get(key) or 0) for t in timings)
    read_n, read_ms, reused = total("prompt_n"), total("prompt_ms"), total("cache_n")
    out_n, out_ms = total("predicted_n"), total("predicted_ms")
    return (f"Reading: {read_n:.0f} tokens in {read_ms / 1000:.0f} s ({read_n / max(read_ms / 1000, 0.001):.1f}/s), "
            f"{reused:.0f} tokens reused from the previous step. "
            f"Writing: {out_n:.0f} tokens in {out_ms / 1000:.0f} s ({out_n / max(out_ms / 1000, 0.001):.1f}/s). "
            f"{len(timings)} requests.")


def main() -> int:
    model_id = sys.argv[1] if len(sys.argv) > 1 else "qwen3.5-4b"
    lines = [f"## AI smoke test: {model_id}", "", f"Machine: {machine()}.", ""]
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        problems = check_pins(client)
    lines += ["### Pinned downloads", "All match." if not problems else "\n".join(f"- {p}" for p in problems), ""]
    print("\n".join(lines))
    if problems:
        return finish(lines, 1)

    t0 = time.monotonic()
    engine.DOWNLOADS.start(model_id, "cpu")
    while engine.DOWNLOADS.status()["state"] in ("downloading", "unpacking"):
        time.sleep(2)
    status = engine.DOWNLOADS.status()
    if status["state"] != "done":
        lines.append(f"Download failed: {status}")
        return finish(lines, 1)
    lines.append(f"Downloaded and checked in {time.monotonic() - t0:.0f} s.")

    t0 = time.monotonic()
    try:
        base, key = engine.ENGINE.ensure(model_id, "cpu")
    except engine.EngineError as exc:
        lines.append(f"Engine didn't start: {exc}")
        return finish(lines, 1)
    lines.append(f"Engine started in {time.monotonic() - t0:.0f} s, using {engine_threads()} threads.")

    tokens = {"in": 0, "out": 0}
    timings: list[dict] = []

    def count(_step, reply, _ok):
        if reply:
            tokens["in"] += reply.tokens_in
            tokens["out"] += reply.tokens_out
            if reply.timings:
                timings.append(reply.timings)

    t0 = time.monotonic()
    result = selftest.run_selftest(Target("local", "openai", base, model_id, key, False), "en", on_reply=count)
    took = time.monotonic() - t0
    engine.ENGINE.stop()
    lines += ["", "### Self-test", f"**{result['level']}**: {result['passed']}/{result['total']} checks "
              f"({result['score']} %), critical failures: {result['critical_failed']}",
              f"Time: {took:.0f} s for {len(selftest.CASES)} ads ({took / len(selftest.CASES):.0f} s per ad); "
              f"tokens in {tokens['in']}, out {tokens['out']}.", speed(timings), ""]
    for case in result["cases"]:
        lines.append(f"- {case['id']}" + (f" (error: {case['error']})" if case["error"] else ""))
        for ch in case["checks"]:
            lines.append(f"  - {'ok' if ch['ok'] else 'FAILED'} {ch['check']}"
                         + ("" if ch["ok"] else f" — got {json.dumps(ch['got'], ensure_ascii=False)}"))
    return finish(lines, 0)


def finish(lines: list[str], code: int) -> int:
    text = "\n".join(lines)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
