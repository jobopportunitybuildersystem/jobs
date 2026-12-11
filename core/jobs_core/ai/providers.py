# SPDX-License-Identifier: AGPL-3.0-or-later
"""Talking to the AI services. Every task goes through complete_json().

Three ways of talking cover every option:
* "openai": the OpenAI-style chat API (/chat/completions). OpenRouter, OpenAI, Gemini,
  Mistral, Groq, Ollama, LM Studio and our own local engine all speak it.
* "anthropic": Anthropic's own Messages API.
* "chatgpt": "Continue with ChatGPT" (the user's ChatGPT plan, see chatgpt.py), which
  uses the Responses API with streaming.

The app always asks for JSON and always checks it with code afterwards (tasks never
trust the answer). Where a service supports it, the JSON shape is also enforced by the
service ("structured output"). Services differ in what they accept, so when one refuses a
parameter, the call is retried once without it and the app remembers that for next time.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime

import httpx

TIMEOUT = httpx.Timeout(20.0, read=300.0)  # local models on a slow computer can take minutes
MAX_OUTPUT_TOKENS = 2048

# group "main" = the big buttons on the AI screen; "more" = under "More options".
PROVIDERS: dict[str, dict] = {
    "local":      {"kind": "openai", "base_url": "", "key": False, "online": False, "cost": "free", "group": "main"},
    "chatgpt":    {"kind": "chatgpt", "base_url": "https://api.openai.com/v1", "key": False, "online": True,
                   "cost": "plan", "group": "main"},
    "openrouter": {"kind": "openai", "base_url": "https://openrouter.ai/api/v1", "key": True, "online": True,
                   "cost": "reported", "group": "main"},
    "openai":     {"kind": "openai", "base_url": "https://api.openai.com/v1", "key": True, "online": True,
                   "cost": "dashboard", "group": "more"},
    "anthropic":  {"kind": "anthropic", "base_url": "https://api.anthropic.com/v1", "key": True, "online": True,
                   "cost": "dashboard", "group": "more"},
    "gemini":     {"kind": "openai", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "key": True, "online": True, "cost": "dashboard", "group": "more"},
    "mistral":    {"kind": "openai", "base_url": "https://api.mistral.ai/v1", "key": True, "online": True,
                   "cost": "dashboard", "group": "more"},
    "groq":       {"kind": "openai", "base_url": "https://api.groq.com/openai/v1", "key": True, "online": True,
                   "cost": "dashboard", "group": "more"},
    # Cloudflare Workers AI: the address includes the user's account ID ({account}); free daily allocation.
    "cloudflare": {"kind": "openai", "base_url": "https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1",
                   "key": True, "online": True, "cost": "dashboard", "group": "more"},
    "ollama":     {"kind": "openai", "base_url": "http://127.0.0.1:11434/v1", "key": False, "online": False,
                   "cost": "free", "group": "more"},
    "lmstudio":   {"kind": "openai", "base_url": "http://127.0.0.1:1234/v1", "key": False, "online": False,
                   "cost": "free", "group": "more"},
    "custom":     {"kind": "openai", "base_url": "", "key": "optional", "online": "url", "cost": "unknown",
                   "group": "more"},
}


class AIError(Exception):
    """Shown to the user. `code` lets the UI react (e.g. "consent", "limit", "key")."""

    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.message = message  # the text written for the user: what a page may show (no traceback)
        self.code = code


@dataclass
class Target:
    """One resolved choice: which service, where, with which key and model."""
    provider: str
    kind: str
    base_url: str
    model: str
    key: str = ""
    online: bool = True


@dataclass
class Reply:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float | None = None      # US$ when the service reports it (OpenRouter does)
    structured: bool = False       # the service enforced the JSON shape
    notes: list[str] = field(default_factory=list)
    timings: dict | None = None    # llama.cpp only: tokens read / reused / written and their speed


# Parameters a given (provider, model) refused, learnt while the app runs.
_REFUSED: dict[tuple[str, str], set[str]] = {}


def is_local_url(url: str) -> bool:
    host = (httpx.URL(url).host or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def openrouter_free(model_id: str) -> bool:
    """OpenRouter's free models: the ones whose name ends in ":free", and its own router that picks
    one of them for each request ("openrouter/free", first in the app's free list). They cost
    nothing, have daily request caps, and the company running the model may keep what is sent."""
    return model_id.endswith(":free") or model_id == "openrouter/free"


NAMES = {"local": "llama.cpp", "chatgpt": "ChatGPT", "openrouter": "OpenRouter", "openai": "OpenAI",
         "anthropic": "Anthropic", "gemini": "Google Gemini", "mistral": "Mistral", "groq": "Groq",
         "cloudflare": "Cloudflare Workers AI", "ollama": "Ollama", "lmstudio": "LM Studio"}


def label(t: "Target") -> str:
    """The service's name in messages ("custom answered with an error" showed the app's own id).
    Brand names, or the address of the person's own AI service: the same in every language."""
    if t.provider in NAMES:
        return NAMES[t.provider]
    return httpx.URL(t.base_url).netloc.decode() if t.base_url else t.provider


def _json(resp: httpx.Response, name: str):
    """The service's answer as JSON. A web page instead (a wrong address, a Wi-Fi login page)
    showed "JSONDecodeError: Expecting value…". Not "format": that is a model's bad answer, worth
    asking again; a page or garbage instead of an answer won't change, and isn't the model's fault."""
    try:
        return resp.json()
    except ValueError:
        raise AIError(f"{name} sent back a web page, not an AI answer: check its address in AI setup.", "address") from None


def _error(resp: httpx.Response, provider: str) -> AIError:
    try:
        body = resp.json()
        detail = body.get("error", body)
        detail = detail.get("message", detail) if isinstance(detail, dict) else detail
    except ValueError:
        detail = resp.text[:300]
    detail = str(detail)[:300]
    if resp.status_code in (401, 403):
        return AIError(f"{provider} refused the key or the sign-in ({resp.status_code}). {detail}", "key")
    if resp.status_code == 402:
        return AIError(f"{provider} says there is no credit left. {detail}", "credit")
    if resp.status_code == 500 and any(w in detail.lower() for w in ("does not match", "parse", "format")):
        # llama-server answers 500 when the model's output doesn't fit the JSON shape
        # (e.g. it ran out of tokens mid-answer): a bad answer, worth one more try.
        return AIError(f"{provider} gave an answer in the wrong format. {detail}", "format")
    if resp.status_code == 429:
        return AIError(f"{provider} says too many requests or the quota is used up. Try again later. {detail}",
                       "rate")
    return AIError(f"{provider} answered with an error ({resp.status_code}). {detail}")


def _refused_param(message: str) -> str | None:
    """Which of our optional parameters a 400 error complains about, if any."""
    m = message.lower()
    for param, words in (("schema", ("response_format", "json_schema", "schema", "text.format")),
                         ("temperature", ("temperature",)),
                         ("max_tokens", ("max_tokens", "max_output_tokens"))):
        if any(w in m for w in words):
            return param
    return None


def extract_json(text: str, required: list[str] | tuple = ()) -> dict:
    """The JSON object in a model's answer. Models add ```json fences, words before or after (which
    may hold braces: "fields like {value}"), or their reasoning in <think>…</think> first (free
    reasoning models do), so taking everything from the first "{" to the last "}" failed on every
    task. Now: reasoning removed, then each complete JSON object in the text is decoded, and the
    one with most of the required keys wins (the last one on a tie: the answer comes after any
    examples the model wrote down)."""
    text = re.sub(r"<think>.*?</think>", " ", text, flags=re.S | re.I)
    text = re.sub(r"^.*?</think>", " ", text, flags=re.S | re.I)   # an opening tag the service cut off
    decoder = json.JSONDecoder()
    best, best_score, saw_brace, inside = None, -1, False, 0
    for m in re.finditer(r"\{", text):
        saw_brace = True
        if m.start() < inside:   # a "{" inside an object already decoded: only whole objects count
            continue
        try:
            value, end = decoder.raw_decode(text, m.start())
        except ValueError:
            continue
        inside = end
        if isinstance(value, dict):
            score = sum(k in value for k in required)
            if score >= best_score:
                best, best_score = value, score
    if best is None:
        if saw_brace:
            raise AIError("The AI's answer wasn't valid JSON.", "format")
        raise AIError("The AI didn't answer in the expected format.", "format")
    return best


# ---------------------------------------------------------------------------
# "Too many requests": wait and try again (free plans allow only a few per minute)
# ---------------------------------------------------------------------------

MAX_WAIT = 120          # seconds: a service that asks for a longer wait makes the app stop and say so
MAX_RETRIES = 5
DAILY_WORDS = ("per day", "per-day", "daily", "requests per day", "rpd", "tokens per day", "tpd")


class Waiter:
    """Waits when a service answers "too many requests" (HTTP 429), at most MAX_WAIT seconds
    each time, and reports the seconds left (the UI shows a countdown)."""

    def __init__(self, on_wait=None, sleep=time.sleep):
        self.on_wait = on_wait or (lambda seconds: None)
        self.sleep = sleep

    def wait(self, seconds: float) -> None:
        left = int(seconds + 0.999)
        while left > 0:
            self.on_wait(left)
            self.sleep(1)
            left -= 1
        self.on_wait(0)


def retry_after(resp: httpx.Response, attempt: int) -> float:
    """How long the service asks us to wait. Reads Retry-After (seconds or a date) and
    X-RateLimit-Reset (a time); otherwise waits 10, 20, 40… seconds."""
    value = resp.headers.get("retry-after", "").strip()
    if value:
        try:
            return max(1.0, float(value))
        except ValueError:
            try:
                return max(1.0, parsedate_to_datetime(value).timestamp() - time.time())
            except (TypeError, ValueError):
                pass
    reset = resp.headers.get("x-ratelimit-reset", "").strip()
    if reset:
        try:
            when = float(reset)
            when = when / 1000 if when > 1e11 else when   # milliseconds since 1970, or seconds
            if when > 1e9:
                return max(1.0, when - time.time())
            return max(1.0, when)                          # some services send "seconds from now"
        except ValueError:
            pass
    return 10.0 * 2 ** attempt


def _send(client: httpx.Client, request: httpx.Request, provider: str, waiter: Waiter | None,
          stream: bool = False) -> httpx.Response:
    """Sends a request; on 429 waits as the service asks and tries again. A daily limit,
    or a wait longer than MAX_WAIT, stops with a clear message instead."""
    for attempt in range(MAX_RETRIES + 1):
        resp = client.send(request, stream=stream)
        if resp.status_code != 429:
            return resp
        resp.read()
        text = resp.text.lower()
        seconds = retry_after(resp, attempt)
        if any(w in text for w in DAILY_WORDS):  # waiting minutes won't help with a daily limit
            when = "" if seconds <= 60 * 2 ** attempt else f" It resets in about {max(1, round(seconds / 3600))} h."
            raise AIError(f"{provider}: today's limit for this plan is used up.{when} {resp.text[:200]}", "rate_daily")
        if waiter is None or attempt == MAX_RETRIES:
            break
        if seconds > MAX_WAIT:
            raise AIError(f"{provider} asked to wait {seconds / 60:.0f} minutes before the next request, "
                          "so the app stopped. Try again later.", "rate_long")
        waiter.wait(seconds)
    raise _error(resp, provider)


# ---------------------------------------------------------------------------
# The three ways of talking
# ---------------------------------------------------------------------------

def _openai_chat(t: Target, system: str, user: str, schema: dict, name: str, client: httpx.Client,
                 waiter: Waiter | None = None) -> Reply:
    refused = _REFUSED.setdefault((t.provider, t.model), set())
    headers = {"Authorization": f"Bearer {t.key}"} if t.key else {}
    for _attempt in range(4):
        body: dict = {"model": t.model, "messages": [{"role": "system", "content": system},
                                                     {"role": "user", "content": user}]}
        if "temperature" not in refused:
            body["temperature"] = 0  # the same ad should give the same answer
        if "max_tokens" not in refused:
            body["max_tokens"] = MAX_OUTPUT_TOKENS
        if "schema" not in refused:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": name, "strict": True, "schema": schema}}
        resp = _send(client, client.build_request("POST", f"{t.base_url.rstrip('/')}/chat/completions", json=body,
                                                  headers=headers), label(t), waiter)
        if resp.status_code in (400, 422):
            param = _refused_param(resp.text)
            if param and param not in refused:
                refused.add(param)
                continue
        if resp.status_code >= 400:
            raise _error(resp, label(t))
        data = _json(resp, label(t))
        try:
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError):
            raise AIError(f"{label(t)} sent an answer the app doesn't understand.") from None
        usage = data.get("usage") or {}
        cost = usage.get("cost")
        reply = Reply(text, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0),
                      float(cost) if isinstance(cost, (int, float)) else None, "schema" not in refused)
        if choice.get("finish_reason") == "length":
            reply.notes.append("cut_off")
        if isinstance(data.get("timings"), dict):
            reply.timings = data["timings"]
        return reply
    raise AIError(f"{label(t)} refused the request.")


def _anthropic(t: Target, system: str, user: str, schema: dict, name: str, client: httpx.Client,
               waiter: Waiter | None = None) -> Reply:
    # The JSON shape is given in the instructions; code checks the answer afterwards.
    body = {"model": t.model, "max_tokens": MAX_OUTPUT_TOKENS, "temperature": 0,
            "system": system + "\nThe JSON must match this JSON Schema:\n" + json.dumps(schema),
            "messages": [{"role": "user", "content": user}]}
    headers = {"x-api-key": t.key, "anthropic-version": "2023-06-01"}
    resp = _send(client, client.build_request("POST", f"{t.base_url}/messages", json=body, headers=headers),
                 label(t), waiter)
    if resp.status_code >= 400:
        raise _error(resp, label(t))
    data = _json(resp, label(t))
    text = "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text")
    usage = data.get("usage") or {}
    reply = Reply(text, int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0))
    if data.get("stop_reason") == "max_tokens":
        reply.notes.append("cut_off")
    return reply


def _chatgpt(t: Target, system: str, user: str, schema: dict, name: str, client: httpx.Client,
             waiter: Waiter | None = None) -> Reply:
    # The ChatGPT plan route requires stream=true and store=false, and takes instructions
    # instead of a system message (OpenAI's "preview limitations" page).
    refused = _REFUSED.setdefault((t.provider, t.model), set())
    for _attempt in range(2):
        body: dict = {"model": t.model, "instructions": system, "store": False, "stream": True,
                      "input": [{"role": "user", "content": [{"type": "input_text", "text": user}]}]}
        if "schema" not in refused:
            body["text"] = {"format": {"type": "json_schema", "name": name, "strict": True, "schema": schema}}
        request = client.build_request("POST", f"{t.base_url}/responses", json=body,
                                       headers={"Authorization": f"Bearer {t.key}"})
        resp = _send(client, request, "ChatGPT", waiter, stream=True)
        try:
            if resp.status_code in (400, 422):
                resp.read()
                if _refused_param(resp.text) == "schema" and "schema" not in refused:
                    refused.add("schema")
                    continue
            if resp.status_code >= 400:
                resp.read()
                raise _error(resp, "ChatGPT")
            return _read_response_stream(resp.iter_lines(), "schema" not in refused)
        finally:
            resp.close()
    raise AIError("ChatGPT refused the request.")


def _read_response_stream(lines, structured: bool) -> Reply:
    """Reads the Responses API event stream. Success only after response.completed."""
    text: list[str] = []
    for line in lines:
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[5:].strip())
        except ValueError:
            continue
        kind = event.get("type", "")
        if kind == "response.output_text.delta":
            text.append(event.get("delta", ""))
        elif kind == "response.completed":
            usage = (event.get("response") or {}).get("usage") or {}
            return Reply("".join(text), int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0),
                         None, structured)
        elif kind in ("response.failed", "error"):
            err = (event.get("response") or {}).get("error") or event.get("error") or {}
            code = str(err.get("code", ""))
            if "usage_limit" in code or "usage_unavailable" in code:
                raise AIError("Your ChatGPT plan's limit for other apps is used up or not available. "
                              "See chatgpt.com/settings/usage.", "limit")
            raise AIError(f"ChatGPT stopped with an error: {err.get('message') or code or 'unknown'}")
        elif kind == "response.incomplete":
            raise AIError("ChatGPT's answer was cut off.", "format")
    raise AIError("The connection to ChatGPT ended before the answer was complete.")


_KINDS = {"openai": _openai_chat, "anthropic": _anthropic, "chatgpt": _chatgpt}


def complete_json(t: Target, system: str, user: str, schema: dict, name: str,
                  client: httpx.Client | None = None, waiter: Waiter | None = None) -> tuple[dict, Reply]:
    """Sends one task and returns (the JSON object, the reply with usage). Never retried
    silently on a bad answer: the task decides what to do with a format error."""
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT)
    try:
        reply = _KINDS[t.kind](t, system, user, schema, name, client, waiter)
    except httpx.TimeoutException:
        raise AIError("The AI took too long to answer.", "timeout") from None
    except httpx.HTTPError as exc:
        where = "the AI on this computer" if not t.online else label(t)
        raise AIError(f"Couldn't reach {where} ({type(exc).__name__}).", "network") from None
    finally:
        if own:
            client.close()
    try:
        return extract_json(reply.text, schema.get("required", []) if isinstance(schema, dict) else []), reply
    except AIError:
        if "cut_off" in reply.notes:   # it said "wasn't valid JSON"; the real reason is the length limit
            raise AIError("The AI's answer was cut off: it reached its length limit.", "format") from None
        raise


def list_models(t: Target, client: httpx.Client | None = None) -> list[dict]:
    """The models this key can use: [{"id", "name", "price_in", "price_out"}] (prices in US$
    per million tokens, only when the service publishes them, as OpenRouter does)."""
    own = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(20.0))
    try:
        if t.provider == "openrouter" and t.key:
            # OpenRouter's model list is public, so it loaded with any key at all and a wrong key
            # only showed at the first task. Its key endpoint checks the key itself; first, as the
            # list is large (seconds on a slow line) and not worth fetching for a key that won't work.
            check = client.get(f"{t.base_url.rstrip('/')}/key", headers={"Authorization": f"Bearer {t.key}"})
            if check.status_code >= 400:
                raise _error(check, label(t))
        if t.kind == "anthropic":
            resp = client.get(f"{t.base_url}/models", params={"limit": 100},
                              headers={"x-api-key": t.key, "anthropic-version": "2023-06-01"})
        elif t.provider == "cloudflare":  # no /models: its own model search, text models only
            resp = client.get(t.base_url.rsplit("/ai/v1", 1)[0] + "/ai/models/search",
                              params={"task": "Text Generation", "per_page": 100},
                              headers={"Authorization": f"Bearer {t.key}"})
        else:
            resp = client.get(f"{t.base_url.rstrip('/')}/models",
                              headers={"Authorization": f"Bearer {t.key}"} if t.key else {})
        if resp.status_code >= 400:
            raise _error(resp, label(t))
        data = _json(resp, label(t))
    except httpx.HTTPError as exc:
        raise AIError(f"Couldn't reach {label(t)} ({type(exc).__name__}).", "network") from None
    finally:
        if own:
            client.close()
    out = []
    if t.provider == "cloudflare":  # {"result": [{"name": "@cf/...", "description", "task": {...}}]}
        for m in data.get("result") or []:
            name = m.get("name") if isinstance(m, dict) else None
            if isinstance(name, str) and name.startswith("@"):
                out.append({"id": name, "name": name})
        return out
    if t.kind == "chatgpt":  # {"models": [{"slug", "display_name", "visibility"}]}
        for m in data.get("models", []):
            if m.get("visibility") == "list" and m.get("slug"):
                out.append({"id": m["slug"], "name": m.get("display_name") or m["slug"]})
        return out
    for m in data.get("data", []):
        if not isinstance(m, dict) or not m.get("id"):
            continue
        arch = m.get("architecture")
        outputs = arch.get("output_modalities") if isinstance(arch, dict) else None
        if isinstance(outputs, list) and outputs != ["text"]:
            continue  # makers of music, pictures or video (OpenRouter lists some at price 0, as "free")
        item = {"id": str(m["id"]), "name": str(m.get("display_name") or m.get("name") or m["id"])}
        price = m.get("pricing") or {}
        try:  # OpenRouter: US$ per token, as strings
            item["price_in"] = round(float(price["prompt"]) * 1e6, 4)
            item["price_out"] = round(float(price["completion"]) * 1e6, 4)
        except (KeyError, TypeError, ValueError):
            pass
        # OpenRouter's free models cost 0 and have daily request caps (see openrouter_free).
        if openrouter_free(item["id"]) or (item.get("price_in") == 0 and item.get("price_out") == 0
                                           and t.provider == "openrouter"):
            item["free"] = True
        out.append(item)
    return sorted(out, key=lambda m: m["name"].lower())
