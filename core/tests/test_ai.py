# SPDX-License-Identifier: AGPL-3.0-or-later
"""The AI layer, with fake AI services: the honesty guard, the job-ad task, the self-test,
the services' quirks, downloads and checksums, ChatGPT sign-in, consent and limits."""

import hashlib
import io
import json
import tarfile
import time
import zipfile

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from jobs_core.ai import catalog, chatgpt, engine, providers, read_ad, selftest, service
from jobs_core.ai.providers import AIError, Target, complete_json

from ai_fakes import PERFECT, FakeOpenAI, case_of, perfect
from test_api import setup


@pytest.fixture
def app_client(client):
    setup(client, "password")
    return client


@pytest.fixture(autouse=True)
def forget_refusals():
    providers._REFUSED.clear()


T = Target("openrouter", "openai", "https://ai.example/v1", "vendor/small", "k", True)

# -- the honesty guard ---------------------------------------------------------------------

AD = """Senior Developer
Acme – Lisbon (remote)

Requirements:
- 5+ years with Python
- Docker is a plus
- Kubernetes

Nice to have
- Rust

Salary: €40.000 – €50.000 gross per year."""


def test_quotes_are_found_whatever_the_punctuation_and_spacing():
    ad = read_ad.Ad(AD)
    assert ad.locate("5+ years with Python") == 4
    assert ad.locate("acme  lisbon") == 1                        # dash and case don't matter
    assert ad.locate("Requirements ... Kubernetes") == 3         # pieces joined with "..."
    assert ad.locate("€40.000 – €50.000 gross per yearly") is not None  # 1 word changed out of 6: accepted
    assert ad.locate("10 years with Java") is None
    assert ad.locate("Py") is None                                # no partial words


def test_required_or_nice_comes_from_keywords_and_headings():
    ad = read_ad.Ad(AD)
    cls = lambda q: read_ad.classify(q, ad.locate(q), ad)
    assert cls("5+ years with Python") == "must"
    assert cls("Docker is a plus") == "nice"
    assert cls("Kubernetes") == "must"          # "Docker is a plus" is an item, not a heading
    assert cls("Rust") == "nice"                # under "Nice to have" (no colon)
    plain = read_ad.Ad("We use:\nPython\nGo")
    assert read_ad.classify("Go", 2, plain) == "unmarked"


def test_facts_without_proof_are_removed():
    raw = {"facts": {"ad_language": "en",
                     "title": {"value": "Senior Developer", "quote": "Senior Developer"},
                     "company": {"value": "Acme Corp", "quote": "Acme – Lisbon"},      # "Corp" isn't in the ad
                     "work_mode": {"value": "hybrid", "quote": "Acme – Lisbon (remote)"},  # quote says remote
                     "salary": {"value": "40,000 to 55,000 a year", "quote": "€40.000 – €50.000 gross per year"},
                     "experience_years": {"value": 5, "quote": "5+ years with Python"},
                     "deadline": {"value": "2026-12-31", "quote": "Apply soon"}}}
    res = read_ad.analyse(AD, raw, "en")
    assert set(res["facts"]) == {"title", "experience_years"}
    reasons = {r["where"]: r["reason"] for r in res["removed"]}
    assert reasons == {"company": "value_not_in_quote", "work_mode": "no_words_for_it",
                       "salary": "number_not_in_quote", "deadline": "quote_not_found"}
    assert "salary" in res["not_stated"] and "salary" in res["questions"]


def test_numbers_written_short_and_in_words_are_accepted():
    ok = read_ad._check_fact
    ad = read_ad.Ad("Pay: 30.000€ a year. Três anos de experiência.")
    assert ok("salary", {"value": "30k a year", "quote": "Pay: 30.000€ a year"}, ad)[0]
    assert ok("experience_years", {"value": 3, "quote": "Três anos de experiência"}, ad)[0]
    assert ok("experience_years", {"value": True, "quote": "Três anos de experiência"}, ad)[0] is None


def test_code_finds_warning_signs_and_shifts_by_itself():
    ad = ("Junior helper\nWork nights and weekends.\nPay a registration fee of 30 euros.\n"
          "Contact us on WhatsApp.\nSend your IBAN.")
    res = read_ad.code_only(ad, "en")
    keys = {f["key"] for f in res["flags"]}
    assert {"pay_to_apply", "messaging_only", "bank_details"} <= keys
    assert res["dealbreaker_facts"]["shifts"] == ["Work nights and weekends."]
    assert res["not_stated"] == [] and res["facts"] == {}   # nothing was looked for without an AI


# -- the whole task with a fake service ---------------------------------------------------------

def test_reading_an_ad_end_to_end_with_three_small_requests():
    fake = FakeOpenAI(perfect, cost=0.0001)
    replies = []
    with fake.client() as c:
        res = read_ad.run(T, selftest.CASES[0]["ad"], "pt-PT", on_reply=lambda s, r, ok: replies.append((s, ok)),
                          client=c)
    assert [s for s, _ in replies] == ["facts", "requirements", "details"]
    # Same instructions and the ad first in every request, so the local engine can reuse its work.
    systems = {r["messages"][0]["content"] for r in fake.requests}
    assert len(systems) == 1 and "European Portuguese" in systems.pop()
    assert all(r["messages"][1]["content"].startswith("JOB AD:\n-----\nData Analyst") for r in fake.requests)
    assert all(r["temperature"] == 0 and r["response_format"]["json_schema"]["strict"] for r in fake.requests)
    assert res["form"] == {"role": "Data Analyst", "company": "Lusotech Solutions", "location": "Porto, Portugal",
                           "work_type": "hybrid", "salary": "€30,000 - €36,000 per year", "deadline": "2026-12-15"}
    assert [r["text"] for r in res["requirements"]["nice"]] == ["Power BI", "Logistics experience"]
    assert res["translated"] is True and res["removed"] == [] and res["failed_steps"] == []
    assert "interview_process" not in res["questions"] and "start_date" in res["questions"]
    assert res["prep"]["brush_up"][:2] == ["SQL", "Python (pandas)"]


def test_length_limits_only_for_local_engines():
    schema = read_ad.STEPS[1]["schema"]
    local, online = read_ad.schema_for(schema, True), read_ad.schema_for(schema, False)
    item = local["properties"]["requirements"]["items"]["properties"]
    assert item["quote"]["maxLength"] == 400 and "maxLength" not in item["kind"]  # enums need no limit
    assert local["properties"]["requirements"]["maxItems"] == 25
    assert "maxItems" not in json.dumps(online) and "maxLength" not in json.dumps(online)


def test_a_service_that_refuses_structured_output_still_works():
    fake = FakeOpenAI(perfect, refuse_schema=True)
    with fake.client() as c:
        data, reply = complete_json(T, "s", "JOB AD:\n-----\n" + selftest.CASES[3]["ad"] + "\nTASK: Find these facts",
                                    {"type": "object"}, "jobs_facts", client=c)
        assert reply.structured is False and data["company"]["value"] == "Northwind Clinics"
        complete_json(T, "s", "JOB AD:\n" + selftest.CASES[3]["ad"] + " TASK: Find these facts", {}, "jobs_facts", client=c)
    # The refusal is remembered: the second request didn't try again.
    assert ["response_format" in r for r in fake.requests] == [True, False, False]


def test_answers_with_fences_or_words_are_read_and_garbage_is_retried_once():
    assert providers.extract_json('Sure!\n```json\n{"a": 1}\n```') == {"a": 1}
    calls = []

    def answer(step, user, body):
        calls.append(step)
        return "not json" if len(calls) == 1 else json.dumps(PERFECT[case_of(user)][step])
    with FakeOpenAI(answer).client() as c:
        res = read_ad.run(T, selftest.CASES[1]["ad"], "en", client=c)
    assert calls[:2] == ["facts", "facts"] and res["facts"]["company"]["value"] == "Minhotec"


def test_errors_are_explained():
    def handler(_request):
        return httpx.Response(401, json={"error": {"message": "Invalid API key"}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c, pytest.raises(AIError) as err:
        complete_json(T, "s", "u", {}, "x", client=c)
    assert err.value.code == "key" and "Invalid API key" in str(err.value)
    # llama-server's answer when the model's output doesn't fit the JSON shape: retried like a bad answer.
    msg = "The model produced output that does not match the expected peg-native format"
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500, json={"error": {"message": msg}}))) as c, \
            pytest.raises(AIError) as err:
        complete_json(T, "s", "u", {}, "x", client=c)
    assert err.value.code == "format"


def test_model_lists_show_prices_when_the_service_has_them():
    with FakeOpenAI(perfect).client() as c:
        models = providers.list_models(T, client=c)
    assert models == [{"id": "vendor/small", "name": "Small", "price_in": 0.1, "price_out": 0.4},
                      {"id": "vendor/big", "name": "vendor/big"}]   # sorted by name


def test_anthropic_and_chatgpt_requests():
    seen = []

    def handler(request):
        seen.append((request.url.path, dict(request.headers), json.loads(request.content)))
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"content": [{"type": "text", "text": '{"ok": true}'}],
                                             "usage": {"input_tokens": 7, "output_tokens": 3}})
        events = [{"type": "response.output_text.delta", "delta": '{"ok": '},
                  {"type": "response.output_text.delta", "delta": "true}"},
                  {"type": "response.completed", "response": {"usage": {"input_tokens": 9, "output_tokens": 2}}}]
        return httpx.Response(200, text="".join(f"event: x\ndata: {json.dumps(e)}\n\n" for e in events))
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        data, reply = complete_json(Target("anthropic", "anthropic", "https://api.anthropic.com/v1", "m", "k"),
                                    "sys", "u", {"type": "object"}, "x", client=c)
        assert data == {"ok": True} and (reply.tokens_in, reply.tokens_out) == (7, 3)
        data, reply = complete_json(Target("chatgpt", "chatgpt", "https://api.openai.com/v1", "m", "tok"),
                                    "sys", "u", {"type": "object"}, "x", client=c)
        assert data == {"ok": True} and reply.tokens_in == 9
    assert seen[0][1]["x-api-key"] == "k" and "JSON Schema" in seen[0][2]["system"]
    body = seen[1][2]
    assert seen[1][1]["authorization"] == "Bearer tok"
    assert body["store"] is False and body["stream"] is True and body["instructions"] == "sys"
    assert not any(m.get("role") == "system" for m in body["input"])  # refused on this route


def test_chatgpt_plan_limit_is_reported():
    lines = ['data: {"type": "response.failed", "response": {"error": {"code": '
             '"subscription_sharing_usage_limit_exceeded"}}}']
    with pytest.raises(AIError) as err:
        providers._read_response_stream(lines, True)
    assert err.value.code == "limit"


# -- the self-test -----------------------------------------------------------------------------

def test_selftest_passes_a_careful_model_and_fails_an_inventing_one():
    with FakeOpenAI(perfect).client() as c:
        good = selftest.run_selftest(T, "en", client=c)
    assert good["level"] == "good" and good["score"] == 100, [ch for case in good["cases"] for ch in case["checks"]
                                                              if not ch["ok"]]

    def inventor(step, user, body):
        answer = json.loads(perfect(step, user, body))
        if step == "facts" and case_of(user) == "pt_onsite_shifts":
            answer["salary"] = {"value": "1000 euros", "quote": "Técnico de Suporte Informático"}  # made up
        if step == "facts" and case_of(user) == "en_scam":
            answer["company"] = {"value": "Online Data Entry", "quote": "Online Data Entry Assistant"}
        return json.dumps(answer)
    with FakeOpenAI(inventor).client() as c:
        bad = selftest.run_selftest(T, "en", client=c)
    # The made-up salary has no proof and is removed by the guard; the invented company
    # passes the guard (its words are in the ad) but the self-test catches it.
    assert bad["level"] == "unreliable" and bad["critical_failed"] == 1


def test_selftest_blames_the_service_not_the_model_when_no_answer_came_back():
    """A service that was down (error 500, or an error page) scored 0 and saved "unreliable" against
    the model; now the test stops with what went wrong, and nothing is saved."""
    sent = []

    def down(r):
        sent.append(r)
        return httpx.Response(500, json={"error": {"message": "Internal server error"}})

    def page(r):
        sent.append(r)
        return httpx.Response(200, text="<html><body>502 Bad Gateway</body></html>")
    for handler, words, code in ((down, "(500)", "error"), (page, "web page", "address")):
        sent.clear()
        with httpx.Client(transport=httpx.MockTransport(handler)) as c, pytest.raises(AIError) as err:
            selftest.run_selftest(T, "en", client=c, waiter=providers.Waiter(sleep=lambda s: None))
        assert words in str(err.value) and err.value.code == code
    assert len(sent) == 1  # a web page instead of an answer stops at once: asking again won't change it

    # A model that answers, but never in the right shape, still scores 0: that one is the model's fault.
    with FakeOpenAI(lambda step, user, body: "Sure! Here is the information you asked for.").client() as c:
        result = selftest.run_selftest(T, "en", client=c)
    assert result["level"] == "unreliable" and result["score"] == 0

    # One case failing still counts against the score, as before.
    calls = {"n": 0}

    def one_case_down(request):
        body = json.loads(request.content)
        if case_of(body["messages"][1]["content"]) == "en_scam":
            return httpx.Response(500, json={"error": {"message": "Internal server error"}})
        calls["n"] += 1
        return FakeOpenAI(perfect).handler(request)
    with httpx.Client(transport=httpx.MockTransport(one_case_down)) as c:
        result = selftest.run_selftest(T, "en", client=c, waiter=providers.Waiter(sleep=lambda s: None))
    assert calls["n"] > 0 and [case["id"] for case in result["cases"] if case["error"]] == ["en_scam"]


# -- downloads -----------------------------------------------------------------------------------

def _spec(data: bytes, name="model.gguf"):
    return catalog.FileSpec(name, "https://dl.example/" + name, len(data), hashlib.sha256(data).hexdigest())


def test_download_checks_the_checksum_and_continues_after_a_break(tmp_path):
    data = b"x" * 3000 + b"y" * 3000
    ranges = []

    def handler(request):
        ranges.append(request.headers.get("range"))
        start = int(request.headers["range"].split("=")[1].rstrip("-")) if "range" in request.headers else 0
        return httpx.Response(206 if start else 200, content=data[start:])
    dest = tmp_path / "m.gguf"
    (tmp_path / "m.gguf.part").write_bytes(data[:2500])  # an earlier, interrupted download
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        engine.download_file(_spec(data), dest, client=c)
        assert dest.read_bytes() == data and ranges == ["bytes=2500-"]
        bad = catalog.FileSpec("b", "https://dl.example/b", len(data), "0" * 64)
        with pytest.raises(engine.EngineError, match="checksum"):
            engine.download_file(bad, tmp_path / "b", client=c)
    assert not (tmp_path / "b").exists() and not (tmp_path / "b.part").exists()


def test_download_picks_up_again_by_itself_when_the_connection_breaks(tmp_path):
    """A 1.2 GB model download broke at 357 MB (RemoteProtocolError) and stopped: the user had to press
    Download again. Now it waits a little and continues where it stopped; it gives up only when
    nothing new arrives several times in a row, and a cancel still works while it waits."""
    data = bytes(range(256)) * 24  # 6144 bytes

    class Breaks(httpx.SyncByteStream):  # sends some, then the connection drops
        def __init__(self, part):
            self.part = part

        def __iter__(self):
            yield self.part
            raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")

    ranges, waits = [], []

    def flaky(request):
        ranges.append(request.headers.get("range"))
        start = int(request.headers["range"].split("=")[1].rstrip("-")) if "range" in request.headers else 0
        if start + 1000 >= len(data):
            return httpx.Response(206, content=data[start:])
        return httpx.Response(206 if start else 200, stream=Breaks(data[start:start + 1000]))
    dest = tmp_path / "m.gguf"
    with httpx.Client(transport=httpx.MockTransport(flaky)) as c:
        engine.download_file(_spec(data), dest, client=c, sleep=waits.append)
    assert dest.read_bytes() == data and not (tmp_path / "m.gguf.part").exists()
    assert ranges == [None] + [f"bytes={n}-" for n in range(1000, 7000, 1000)]
    assert sum(waits) == 6 * 2  # every break came after new data: always the shortest wait

    def offline(request):
        ranges.append(request)
        raise httpx.ConnectError("[Errno 101] Network is unreachable", request=request)
    ranges.clear(), waits.clear()
    with httpx.Client(transport=httpx.MockTransport(offline)) as c, \
            pytest.raises(engine.EngineError, match="continues where it stopped"):
        engine.download_file(_spec(data, "n.gguf"), tmp_path / "n.gguf", client=c, sleep=waits.append)
    assert len(ranges) == engine.DOWNLOAD_RETRIES and sum(waits) == 2 + 4 + 8 + 16

    ranges.clear()
    with httpx.Client(transport=httpx.MockTransport(offline)) as c, pytest.raises(engine.EngineError, match="cancelled"):
        engine.download_file(_spec(data, "n.gguf"), tmp_path / "n.gguf", client=c, sleep=lambda s: None,
                             cancelled=lambda: len(ranges) > 0)
    assert len(ranges) == 1


def test_unsafe_packages_are_refused(tmp_path):
    zpath = tmp_path / "evil.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("../../outside.txt", "x")
    with pytest.raises(engine.EngineError):
        engine._safe_extract(zpath, tmp_path / "out")
    tpath = tmp_path / "evil.tar.gz"
    with tarfile.open(tpath, "w:gz") as tf:
        info = tarfile.TarInfo("../outside.txt")
        info.size = 1
        tf.addfile(info, io.BytesIO(b"x"))
    with pytest.raises((engine.EngineError, tarfile.TarError)):
        engine._safe_extract(tpath, tmp_path / "out2")
    assert not (tmp_path / "outside.txt").exists()


def test_engine_install_from_fake_files(monkeypatch, tmp_path):
    """The whole download job, with tiny fake engine and model files."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name in ("llama-b1/llama-server", "llama-b1/llama-server.exe"):  # Linux or Windows name
            info = tarfile.TarInfo(name)
            payload = b"#!/bin/sh\necho fake\n"
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
    eng, model = buf.getvalue(), b"GGUF fake model"
    monkeypatch.setattr(catalog, "platform_key", lambda: "linux-x64")
    monkeypatch.setitem(catalog.ENGINES, ("linux-x64", "cpu"), [_spec(eng, "engine.tar.gz")])
    spec = catalog.MODELS[0]
    monkeypatch.setitem(catalog.MODEL_BY_ID, spec.id, catalog.ModelSpec(**{**spec.__dict__, "file": _spec(model)}))
    files = {"/engine.tar.gz": eng, "/model.gguf": model}
    d = engine.Downloader()
    d.start(spec.id, "cpu", client_factory=lambda: httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, content=files[r.url.path]))))
    for _ in range(600):  # up to 30 s: CI runners (Windows) can be slow
        if d.status()["state"] != "downloading" and d.status()["state"] != "unpacking":
            break
        time.sleep(0.05)
    assert d.status()["state"] == "done", d.status()
    assert engine.installed() == {"engines": ["cpu"], "models": [spec.id]}
    if engine.sys.platform != "win32":
        assert engine.server_binary(engine.engine_dir("cpu")).stat().st_mode & 0o111  # can be run


def test_engine_command_stays_on_this_computer():
    cmd = engine.server_command(engine.Path("/e/llama-server"), engine.Path("/m.gguf"), 4321, "secret", "cpu")
    joined = " ".join(cmd)
    assert "-t" not in cmd and "--threads" not in cmd  # llama.cpp picks the real cores itself
    for part in ["--host 127.0.0.1", "--port 4321", "--api-key secret", "--offline", "--no-webui",
                 "--reasoning off", "-ngl 0"]:
        assert part in joined


def test_catalog_pins_are_complete():
    for files in catalog.ENGINES.values():
        for f in files:
            assert f.url.startswith("https://github.com/ggml-org/llama.cpp/releases/download/b12359/")
            assert len(f.sha256) == 64 and f.size > 1_000_000
    for m in catalog.MODELS:
        assert f"/resolve/{m.revision}/" in m.file.url and len(m.revision) == 40 and len(m.file.sha256) == 64
    assert catalog.recommend(16 * 1024 ** 3 * 0.96) == "qwen3.5-4b"
    assert catalog.recommend(8 * 1024 ** 3) == "qwen3.5-2b"
    assert catalog.recommend(64 * 1024 ** 3) == "qwen3.5-4b"   # 9B is never the default


# -- ChatGPT sign-in -----------------------------------------------------------------------------

def _id_server(nonce, client_id, scope="openid email offline_access resource.invoke chatgpt.tokens.use.direct"):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())) | {"kid": "k1"}
    id_token = jwt.encode({"iss": chatgpt.ISSUER, "aud": client_id, "sub": "user-1", "email": "ana@example.com",
                           "exp": int(time.time()) + 600, "nonce": nonce}, key, "RS256", headers={"kid": "k1"})
    posts = []

    def handler(request):
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json={"issuer": chatgpt.ISSUER, "jwks_uri": "https://auth.openai.com/jwks",
                                             "revocation_endpoint": "https://auth.openai.com/revoke"})
        if request.url.path == "/jwks":
            return httpx.Response(200, json={"keys": [jwk]})
        posts.append(dict(httpx.QueryParams(request.content.decode())))
        return httpx.Response(200, json={"id_token": id_token, "access_token": "at-1", "refresh_token": "rt-1",
                                         "expires_in": 3600, "scope": scope, "token_type": "Bearer"})
    return httpx.Client(transport=httpx.MockTransport(handler)), posts


def test_chatgpt_sign_in_checks_everything():
    ctx = {"state": "s1", "nonce": "n1", "verifier": "v" * 50, "redirect": "http://127.0.0.1:1455/auth/callback",
           "client_id": "dynamic_agent_client", "host_id": "urn:uuid:1", "saved_client": None}
    client, posts = _id_server("n1", "oaiapp_123")
    with client:
        rec = chatgpt.finish(ctx, {"state": "s1", "code": "c", "client_id": "oaiapp_123"}, client)
        assert rec["email"] == "ana@example.com" and rec["client_id"] == "oaiapp_123"
        assert posts[0] == {"grant_type": "authorization_code", "client_id": "oaiapp_123", "code": "c",
                            "code_verifier": "v" * 50, "redirect_uri": ctx["redirect"], "resource": chatgpt.RESOURCE}
        for result, error in [({"state": "bad", "code": "c", "client_id": "x"}, "state_mismatch"),
                              ({"state": "s1", "error": "access_denied"}, "denied"),
                              ({"state": "s1", "code": "c"}, "registration_incomplete")]:
            with pytest.raises(chatgpt.SignInError, match=error):
                chatgpt.finish(ctx, result, client)
        with pytest.raises(chatgpt.SignInError, match="nonce"):
            chatgpt.finish(ctx | {"nonce": "other"}, {"state": "s1", "code": "c", "client_id": "oaiapp_123"}, client)
    client, _ = _id_server("n1", "oaiapp_123", scope="openid email")
    with client, pytest.raises(chatgpt.SignInError, match="plan_not_enabled"):
        chatgpt.finish(ctx, {"state": "s1", "code": "c", "client_id": "oaiapp_123"}, client)


def test_chatgpt_sign_in_address(app_client, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    monkeypatch.setattr(chatgpt.webbrowser if hasattr(chatgpt, "webbrowser") else __import__("webbrowser"),
                        "open", lambda url: False)
    r = app_client.post("/api/ai/chatgpt/start")
    assert r.status_code == 200 and r.json()["opened"] is False
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.json()["url"]).query).items()}
    assert q["client_id"] == "dynamic_agent_client" and q["agent_name_hint"] == "J.O.B.S."
    assert q["scope"] == chatgpt.SCOPES and q["code_challenge_method"] == "S256"
    assert q["redirect_uri"].startswith("http://127.0.0.1:") and q["redirect_uri"].endswith("/auth/callback")
    assert q["ext_agent_host_id"].startswith("urn:uuid:")
    app_client.post("/api/ai/chatgpt/cancel")


class _MemDb(dict):
    get = dict.get

    def set(self, key, value):
        self[key] = value


def _wait_ended(sign_in, seconds=30):
    end = time.time() + seconds
    while sign_in.history[-1]["ended"] == "waiting" and time.time() < end:
        time.sleep(0.05)
    return sign_in.history[-1]


def test_chatgpt_sign_in_timeout_and_diagnostics(monkeypatch):
    """A Windows tester took longer than the wait (making a new account): the browser then found
    nothing at 127.0.0.1 ("Unable to connect"). The end is now an error state, and the
    diagnostics note says how it ended, without codes."""
    import socket
    from urllib.parse import parse_qs, urlsplit
    monkeypatch.setattr(chatgpt, "SIGN_IN_TIMEOUT", 1)
    s = chatgpt.SignIn()
    url = s.start(_MemDb())
    port = int(urlsplit(parse_qs(urlsplit(url).query)["redirect_uri"][0]).port)
    note = _wait_ended(s)
    assert s.state == {"state": "error", "error": "timeout"}
    assert note["ended"] == "timeout" and note["browser_came_back"] is False and note["port"] == port
    with pytest.raises(OSError):  # what the tester's browser met: nothing listening any more
        socket.create_connection(("127.0.0.1", port), timeout=2).close()

    # In time: the browser's visit is noted, and a failed code exchange ends as an error, not "waiting".
    monkeypatch.setattr(chatgpt, "SIGN_IN_TIMEOUT", 30)
    fail = lambda **kw: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"error": "invalid_grant"})), **kw)
    url = s.start(_MemDb(), client_factory=fail)
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert httpx.get(q["redirect_uri"] + f"?code=abc&state={q['state']}", timeout=5).status_code == 200
    note = _wait_ended(s)
    assert s.state["state"] == "error" and note["browser_came_back"] is True and note["ended"] == s.state["error"]
    assert len(s.history) == 2 and "abc" not in json.dumps(s.history)


def _query(url):
    from urllib.parse import parse_qs, urlsplit
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def _openai(grants):
    """A stand-in auth.openai.com whose code exchanges answer in turn from `grants` ("refuse" or a
    client id to sign in), plus the discovery and keys for the ID token."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())) | {"kid": "k1"}
    posts = []

    def handler(request):
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json={"issuer": chatgpt.ISSUER, "jwks_uri": "https://auth.openai.com/jwks"})
        if request.url.path == "/jwks":
            return httpx.Response(200, json={"keys": [jwk]})
        posts.append(dict(httpx.QueryParams(request.content.decode())))
        grant = grants[len(posts) - 1]
        if grant == "refuse":
            return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Invalid authorization code"})
        id_token = jwt.encode({"iss": chatgpt.ISSUER, "aud": grant, "sub": "user-1", "email": "ana@example.com",
                               "exp": int(time.time()) + 600, "nonce": nonces[-1]}, key, "RS256", headers={"kid": "k1"})
        return httpx.Response(200, json={"id_token": id_token, "access_token": "at-1", "refresh_token": "rt-1",
                                         "expires_in": 3600, "scope": chatgpt.SCOPES, "token_type": "Bearer"})
    nonces = []
    return (lambda **kw: httpx.Client(transport=httpx.MockTransport(handler), **kw)), posts, nonces


def test_chatgpt_refused_code_signs_in_again_with_the_issued_client():
    """A Windows tester's first sign-in: the browser came back with a code and a newly issued client
    id, OpenAI refused the code (invalid_grant), and J.O.B.S. said "expired" and threw the id away,
    so every retry registered from scratch. OpenAI's guide: keep the issued id, and on invalid_grant
    start a fresh authorization with it. That now happens once by itself, in the same browser tab."""
    factory, posts, nonces = _openai(["refuse", "oaiapp_9"])
    db, s = _MemDb(), chatgpt.SignIn()
    q = _query(s.start(db, client_factory=factory))
    assert q["client_id"] == "dynamic_agent_client" and q["agent_name_hint"] == "J.O.B.S."
    nonces.append(q["nonce"])
    back = httpx.get(q["redirect_uri"] + f"?code=abc&state={q['state']}&client_id=oaiapp_9", timeout=10)
    assert back.status_code == 302  # the browser goes straight to the fresh sign-in
    again = _query(back.headers["location"])
    assert posts[0]["client_id"] == "oaiapp_9" and posts[0]["code"] == "abc"
    assert again["client_id"] == "oaiapp_9" and "agent_name_hint" not in again
    assert again["ext_agent_host_id"] == q["ext_agent_host_id"] and again["state"] != q["state"]
    status = s.collect(db)
    assert status["state"] == "waiting" and status["again"] is True and status["url"] == back.headers["location"]
    assert db[chatgpt.DB_CLIENT] == "oaiapp_9"  # kept before anything else could fail
    first = s.history[-2]
    assert first["ended"] == "invalid_grant, signing in again" and first["detail"] == "Invalid authorization code"

    nonces.append(again["nonce"])
    done = httpx.get(again["redirect_uri"] + f"?code=def&state={again['state']}", timeout=10)
    assert done.status_code == 200 and "Signed in" in done.text
    assert s.collect(db)["state"] == "done" and chatgpt.load(db)["client_id"] == "oaiapp_9"
    assert posts[1]["client_id"] == "oaiapp_9" and posts[1]["redirect_uri"] == again["redirect_uri"]
    assert "abc" not in json.dumps(s.history) and "def" not in json.dumps(s.history)


def test_chatgpt_refused_twice_stops_and_next_try_keeps_the_client():
    factory, posts, nonces = _openai(["refuse", "refuse"])
    db, s = _MemDb(), chatgpt.SignIn()
    q = _query(s.start(db, client_factory=factory))
    back = httpx.get(q["redirect_uri"] + f"?code=abc&state={q['state']}&client_id=oaiapp_9", timeout=10)
    again = _query(back.headers["location"])
    end = httpx.get(again["redirect_uri"] + f"?code=def&state={again['state']}", timeout=10)
    assert end.status_code == 200 and "didn't finish" in end.text  # no "Signed in" when it wasn't
    assert s.collect(db) == {"state": "error", "error": "invalid_grant"} and len(posts) == 2
    # The user's next click uses the issued id, never a new registration.
    nxt = _query(s.start(db, client_factory=factory))
    assert nxt["client_id"] == "oaiapp_9" and "agent_name_hint" not in nxt
    s.cancel()


def test_chatgpt_dead_refresh_token_keeps_the_client_and_asks_to_sign_in():
    db = _MemDb()
    chatgpt.save(db, {"email": "ana@example.com", "client_id": "oaiapp_9", "access_token": "at", "refresh_token": "rt",
                      "expires_at": time.time() - 10, "scopes": [chatgpt.PLAN_SCOPE]})
    refused = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"error": "refresh_token_reused"})))
    with pytest.raises(chatgpt.SignInError, match="refresh_failed"):
        chatgpt.access_token(db, refused)
    assert chatgpt.summary(db)["signed_in"] is False and db[chatgpt.DB_CLIENT] == "oaiapp_9"
    # A passing outage keeps everything (OpenAI: don't erase credentials for those).
    chatgpt.save(db, {"email": "a", "client_id": "oaiapp_9", "access_token": "at", "refresh_token": "rt",
                      "expires_at": time.time() - 10, "scopes": [chatgpt.PLAN_SCOPE]})
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503, text="busy")))
    with pytest.raises(chatgpt.SignInError):
        chatgpt.access_token(db, down)
    assert chatgpt.summary(db)["signed_in"] is True
    chatgpt.sign_out(db, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))))
    assert not db[chatgpt.DB_CLIENT] and not chatgpt.summary(db)["signed_in"]


def test_chatgpt_never_shares_a_taken_port(monkeypatch):
    """Windows lets a second listener onto a port in use when "reuse address" is on, and then either
    one may get the browser's answer. A taken port must make the sign-in use another one."""
    import socket
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))  # another program on the callback port
    taken.listen(1)
    monkeypatch.setattr(chatgpt, "CALLBACK_PORT", taken.getsockname()[1])
    try:
        s = chatgpt.SignIn()
        q = _query(s.start(_MemDb()))
        assert q["redirect_uri"].startswith("http://127.0.0.1:")
        assert f":{chatgpt.CALLBACK_PORT}/" not in q["redirect_uri"]
        s.cancel()
    finally:
        taken.close()


# -- consent, limits and the API ---------------------------------------------------------------

def test_no_ai_still_gives_the_checks_code_can_do(app_client):
    r = app_client.post("/api/ai/read-ad", json={"text": "Cleaner wanted. Night shifts. Pay a registration fee first."})
    assert r.status_code == 200 and r.json()["state"] == "done"
    res = r.json()["result"]
    assert res["provider"] == "none" and any(f["key"] == "pay_to_apply" for f in res["flags"])


def test_saving_a_key_asks_the_service_if_it_takes_it(app_client, monkeypatch):
    """Any text without spaces was "Key saved.", and a wrong key only showed at the first task."""
    c = app_client
    seen = []
    offline = service.KEY_CHECK_CLIENT  # the tests' "no connection" (conftest.py)

    def service_says(key_ok):
        def handler(r):
            seen.append(r.url.path)
            good = r.headers.get("authorization") == "Bearer sk-or-good"
            if r.url.path.endswith("/key") and not (good and key_ok):
                return httpx.Response(401, json={"error": {"message": "Missing Authentication header", "code": 401}})
            return httpx.Response(200, json={"data": [{"id": "meta/llama:free"}]})
        monkeypatch.setattr(service, "KEY_CHECK_CLIENT", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    service_says(key_ok=True)
    r = c.put("/api/ai/key", json={"provider": "openrouter", "key": "sk-or-good"}).json()
    assert r == {"ok": True, "check": "ok"} and seen == ["/api/v1/key", "/api/v1/models"]
    r = c.put("/api/ai/key", json={"provider": "openrouter", "key": "sk-or-made-up"}).json()
    assert r["check"] == "refused" and "(401)" in r["detail"]
    # kept all the same (a restricted OpenAI key may not list models, yet do the tasks), and said why
    assert c.get("/api/ai").json()["config"]["keys"]["openrouter"] is True
    # no connection: saved, checked at the first task
    monkeypatch.setattr(service, "KEY_CHECK_CLIENT", offline)
    r = c.put("/api/ai/key", json={"provider": "groq", "key": "gsk-abc"}).json()
    assert r["check"] == "unchecked" and "Couldn't reach" in r["detail"]
    # Cloudflare needs its account ID before anything can be asked
    r = c.put("/api/ai/key", json={"provider": "cloudflare", "key": "cf-token"}).json()
    assert r["check"] == "unchecked" and "account ID" in r["detail"]


def test_online_ai_asks_first_and_has_no_limits(app_client, monkeypatch):
    c = app_client
    assert c.put("/api/ai", json={"provider": "openrouter", "model": "vendor/small"}).status_code == 200
    assert c.put("/api/ai/key", json={"provider": "openrouter", "key": "sk-or-123"}).status_code == 200
    cfg = c.get("/api/ai").json()["config"]
    assert cfg["keys"]["openrouter"] is True and "sk-or-123" not in json.dumps(cfg)
    ad = selftest.CASES[0]["ad"]
    # No monthly limits (removed Nov 2026): the first question is only what will be sent.
    assert not any(k.startswith("limit") for k in cfg)
    assert c.put("/api/ai", json={"limit_usd": 5}).status_code == 400  # not a setting any more
    r = c.post("/api/ai/read-ad", json={"text": ad})
    assert r.status_code == 428 and r.json()["code"] == "consent"
    assert r.json()["preview"]["sent"].startswith("Data Analyst") and r.json()["preview"]["requests"] == 3

    fake = FakeOpenAI(perfect, cost=0.002)
    real = httpx.Client
    monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(fake.handler), **kw))
    job = c.post("/api/ai/read-ad", json={"text": ad, "consent": "always"}).json()
    for _ in range(600):  # up to 30 s: CI runners (Windows) can be slow
        job = c.get(f"/api/ai/jobs/{job['id']}").json()
        if job["state"] != "running":
            break
        time.sleep(0.05)
    assert job["state"] == "done", job
    assert job["result"]["form"]["company"] == "Lusotech Solutions"
    used = c.get("/api/ai").json()["usage"]
    assert used["requests"] == 3 and used["cost"] == 0.006
    # "always" was saved: no question the next time, and spending more doesn't stop it.
    assert c.get("/api/ai").json()["config"]["consent"]["read_ad"] == "always"
    r = c.post("/api/ai/read-ad", json={"text": ad})
    assert r.status_code == 200
    # The read is kept and can be linked to the saved job.
    app = c.post("/api/applications", json={"company": "Lusotech Solutions"}).json()
    assert c.post(f"/api/ad-reads/{job['result']['ad_read_id']}/link", json={"application_id": app["id"]}).status_code == 200
    saved = c.get(f"/api/applications/{app['id']}/ad-read").json()["ad_read"]
    assert saved["ad_text"] == ad and saved["result"]["facts"]["salary"]["value"]


def test_config_is_validated(app_client):
    c = app_client
    for bad in [{"provider": "skynet"}, {"custom_url": "http://ai.example.com"},
                {"local": {"model": "huge", "accel": "cpu"}}, {"consent": {"read_ad": "never"}}]:
        assert c.put("/api/ai", json=bad).status_code == 400, bad
    assert c.put("/api/ai", json={"custom_url": "http://127.0.0.1:8080/v1"}).status_code == 200
    assert c.put("/api/ai", json={"provider": "custom"}).json()["provider"] == "custom"
    assert service.is_online({"provider": "custom", "custom_url": "http://127.0.0.1:8080/v1"}) is False
    r = c.post("/api/ai/read-ad", json={"text": selftest.CASES[0]["ad"]})
    assert r.status_code == 400 and r.json()["code"] == "no_model"   # local address: no consent asked


def test_local_choice_needs_a_download_first(app_client):
    c = app_client
    c.put("/api/ai", json={"provider": "local", "local": {"model": "qwen3.5-4b", "accel": "cpu"}})
    job = c.post("/api/ai/read-ad", json={"text": selftest.CASES[0]["ad"]}).json()
    for _ in range(600):  # up to 30 s: CI runners (Windows) can be slow
        job = c.get(f"/api/ai/jobs/{job['id']}").json()
        if job["state"] != "running":
            break
        time.sleep(0.05)
    assert job["state"] == "error" and job["code"] == "engine" and "download" in job["error"]
    info = c.get("/api/ai").json()
    assert {m["id"] for m in info["catalog"]["models"]} == {"qwen3.5-2b", "qwen3.5-4b", "qwen3.5-9b"}


# -- waiting when a service says "too many requests" -----------------------------------------------

def test_too_many_requests_waits_as_asked_then_continues():
    answers = [httpx.Response(429, headers={"retry-after": "3"}, json={"error": {"message": "Rate limit reached "
               "for model on tokens per minute (TPM). Please try again in 2.5s."}}),
               httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": 1}'}}], "usage": {}})]
    slept, shown = [], []
    waiter = providers.Waiter(on_wait=shown.append, sleep=slept.append)
    with httpx.Client(transport=httpx.MockTransport(lambda r: answers.pop(0))) as c:
        data, _ = complete_json(T, "s", "u", {}, "x", client=c, waiter=waiter)
    assert data == {"ok": 1} and len(slept) == 3 and shown == [3, 2, 1, 0]


def test_long_waits_and_daily_limits_stop_with_a_clear_message():
    def run(resp):
        with httpx.Client(transport=httpx.MockTransport(lambda r: resp)) as c, pytest.raises(AIError) as err:
            complete_json(T, "s", "u", {}, "x", client=c, waiter=providers.Waiter(sleep=lambda s: None))
        return err.value.code
    assert run(httpx.Response(429, headers={"retry-after": "600"}, json={"error": {"message": "slow down"}})) == "rate_long"
    assert run(httpx.Response(429, json={"error": {"message": "Rate limit exceeded: free-models-per-day"}})) == "rate_daily"
    reset_ms = str(int((time.time() + 30) * 1000))
    assert 25 <= providers.retry_after(httpx.Response(429, headers={"x-ratelimit-reset": reset_ms}), 0) <= 31


def test_free_models_are_marked():
    def handler(_r):
        return httpx.Response(200, json={"data": [{"id": "meta/llama:free", "pricing": {"prompt": "0", "completion": "0"}},
                                                  {"id": "x/paid", "pricing": {"prompt": "0.000001", "completion": "0.000002"}}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        models = providers.list_models(T, client=c)
    assert [m.get("free", False) for m in models] == [True, False]


def test_openrouters_free_router_counts_as_free_everywhere():
    """"openrouter/free" (OpenRouter's router to its free models, first in the free list) was called a
    paid model, and CVs sent to it skipped the "may keep what you send" question free models get."""
    assert providers.openrouter_free("openrouter/free") and providers.openrouter_free("meta/llama:free")
    assert not providers.openrouter_free("openrouter/auto") and not providers.openrouter_free("x/paid")
    cfg = service.get_config(_MemDB()) | {"provider": "openrouter", "models": {"openrouter": "openrouter/free"}}
    assert service.may_train(cfg) == "openrouter_free"


def test_model_lists_leave_out_music_picture_and_video_makers():
    """OpenRouter lists music makers (Lyria) at price 0, so they showed as free models for the tasks."""
    def handler(_r):
        zero = {"prompt": "0", "completion": "0"}
        return httpx.Response(200, json={"data": [
            {"id": "openrouter/free", "name": "Free Models Router", "pricing": zero,
             "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]}},
            {"id": "google/lyria-3-clip-preview", "pricing": zero,
             "architecture": {"output_modalities": ["text", "audio"]}},
            {"id": "x/picture-maker", "pricing": zero, "architecture": {"output_modalities": ["image", "text"]}},
            {"id": "y/no-details"}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        models = providers.list_models(T, client=c)
    assert [(m["id"], m.get("free", False)) for m in models] == [("openrouter/free", True), ("y/no-details", False)]


def test_loading_openrouter_models_checks_the_key():
    """OpenRouter's model list is public: a wrong key loaded the list fine and only failed at the first task."""
    seen = []

    def handler(r):
        seen.append((r.url.path, r.headers.get("authorization")))
        if r.url.path.endswith("/key"):
            return httpx.Response(401, json={"error": {"message": "Missing Authentication header", "code": 401}})
        return httpx.Response(200, json={"data": [{"id": "meta/llama:free"}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c, pytest.raises(AIError) as err:
        providers.list_models(T, client=c)
    assert err.value.code == "key" and seen == [("/v1/key", "Bearer k")]  # the (large) list isn't fetched
    # other services check the key on the list itself: no extra request
    seen.clear()
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        providers.list_models(Target("groq", "openai", "https://api.groq.example/v1", "", "k", True), client=c)
    assert [p for p, _ in seen] == ["/v1/models"]


# -- personal data and services that may train on it -------------------------------------------

def test_personal_data_to_a_service_that_may_train_is_asked_separately_the_first_time(monkeypatch):
    monkeypatch.setitem(service.TASK_INFO, "cv", {"personal": True})
    saved = {}

    class DB:
        def get(self, key):
            return None

        def set(self, key, value):
            saved[key] = value
    cfg = service.get_config(DB()) | {"provider": "mistral", "models": {"mistral": "m"}}
    cfg["consent"] = {"cv": "always"}       # "always" for safe services doesn't cover this one
    preview = lambda: {"sent": "my CV"}
    with pytest.raises(service.ConsentNeeded) as err:
        service.check_consent(DB(), cfg, "cv", "", preview)
    assert err.value.preview["personal"] is True and err.value.preview["training"] == "mistral"
    service.check_consent(DB(), cfg, "cv", "once", preview)            # goes; asks again next time
    with pytest.raises(service.ConsentNeeded):
        service.check_consent(DB(), cfg, "cv", "", preview)
    service.check_consent(DB(), cfg, "cv", "always", preview)          # the user's choice is kept
    assert cfg["consent"]["cv|mistral"] == "always"
    service.check_consent(DB(), cfg, "cv", "", preview)
    assert service.may_train({**cfg, "provider": "openrouter", "models": {"openrouter": "x:free"}}) == "openrouter_free"
    assert service.may_train({**cfg, "provider": "local"}) == ""


# -- progress and time left ----------------------------------------------------------------------

class _MemDB:
    """Just enough of the database for the AI configuration."""
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now


def _run(clock_time, db, steps, size=500, key="local|m|cpu"):
    """Runs a fake job whose steps take the given seconds; returns the job."""
    names = ["engine"] + [f"read_ad:{i}" for i in range(len(steps) - 1)]
    job = {"state": "running", "started": clock_time.now}
    c = service.Clock(db, job, key, names, size)
    for i, secs in enumerate(steps):
        clock_time.now += secs
        c.at(i + 1)
    c.save()
    return job


def test_time_left_is_unknown_the_first_time_then_follows_the_measured_speed(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(service, "time", fake)
    db = _MemDB()
    first = {"state": "running", "started": fake.now}
    names = ["engine", "read_ad:0", "read_ad:1", "read_ad:2"]
    service.Clock(db, first, "local|m|cpu", names, 500)
    fake.now += 7
    shown = service.timing(first)
    assert shown["left"] is None and shown["fraction"] is None and shown["elapsed"] == 7

    _run(fake, db, [5, 20, 10, 10])
    speed = service.get_config(db)["speed"]["local|m|cpu"]
    assert speed == {"chars": 500, "steps": {"engine": 5.0, "read_ad:0": 20.0, "read_ad:1": 10.0, "read_ad:2": 10.0}}

    job = {"state": "running", "started": fake.now}
    c = service.Clock(db, job, "local|m|cpu", names, 500)
    assert service.timing(job)["left"] == 45
    fake.now += 5
    c.at(1)
    fake.now += 10
    shown = service.timing(job)
    assert shown["left"] == 30 and shown["fraction"] == round(15 / 45, 3) and not shown["slow"]
    assert job["phase"] == "work" and (job["n"], job["of"]) == (1, 3)
    job["waited"] = 4  # the service asked to wait 4 s: not the AI being slow
    assert service.timing(job)["left"] == 34
    fake.now += 60
    assert service.timing(job)["slow"]


def test_speed_average_follows_new_runs_and_scales_with_ad_length(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(service, "time", fake)
    db = _MemDB()
    _run(fake, db, [5, 20, 10, 10])
    _run(fake, db, [0.2, 30, 10, 10])  # engine already running: its 0.2 s isn't kept
    steps = service.get_config(db)["speed"]["local|m|cpu"]["steps"]
    assert steps["engine"] == 5.0 and steps["read_ad:0"] == 24.0
    job = {"state": "running", "started": fake.now}
    service.Clock(db, job, "local|m|cpu", ["read_ad:0"], 1000)  # an ad twice as long
    assert job["plan"] == [24.0 * 1.5]


def test_portuguese_article_is_not_part_of_the_company_name():
    assert read_ad.strip_article("A Minhotec") == "Minhotec"
    assert read_ad.strip_article("Os Gigantes do Norte") == "Gigantes do Norte"
    assert read_ad.strip_article("Azure Labs") == "Azure Labs"
    assert read_ad.strip_article("A") == "A"
    raw = {"facts": {"company": {"value": "A Minhotec", "quote": "A Minhotec, empresa de serviços"}}}
    ad = "Técnico de Suporte\nA Minhotec, empresa de serviços informáticos em Braga, procura um técnico para a equipa de apoio."
    assert read_ad.analyse(ad, raw, "pt-PT")["facts"]["company"]["value"] == "Minhotec"


# -- graphics card: clean environment, which chip ran it, the card check ----------------------------

def test_engine_does_not_inherit_the_app_bundles_libraries(monkeypatch):
    monkeypatch.setattr(engine.sys, "platform", "linux")
    monkeypatch.setattr(engine.sys, "frozen", True, raising=False)
    monkeypatch.setattr(engine.sys, "_MEIPASS", "/tmp/_MEI123", raising=False)
    monkeypatch.setenv("APPDIR", "/tmp/.mount_JOBS")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEI123")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/tmp/.mount_JOBS/usr/lib:/opt/cuda/lib64")
    env = engine.engine_env()
    assert env["LD_LIBRARY_PATH"] == "/opt/cuda/lib64" and "LD_LIBRARY_PATH_ORIG" not in env
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG")  # there was none before the app started
    assert "LD_LIBRARY_PATH" not in engine.engine_env()


def test_ran_on_reads_llama_cpp_start_up_messages():
    gpu = ("0.00.003 I load_backend: loaded Vulkan backend from /e/libggml-vulkan.so\n"
           "llama_model_load_from_file_impl: using device Vulkan0 (NVIDIA GeForce RTX 2060) (0000:01:00.0) - 5711 MiB free\n"
           "load_tensors: offloaded 37/37 layers to GPU\n")
    assert engine.read_ran_on(gpu, "vulkan") == {"accel": "vulkan", "vulkan": True,
                                                 "devices": ["NVIDIA GeForce RTX 2060"], "layers": [37, 37]}
    cpu = "0.00.017 I load_backend: loaded CPU backend from /e/libggml-cpu-zen2.so\n"
    assert engine.read_ran_on(cpu, "vulkan") == {"accel": "vulkan", "vulkan": False, "devices": [], "layers": None}


def test_card_check_recommends_the_graphics_card_and_a_model_that_fits():
    listed = ("ggml_vulkan: 0 = NVIDIA GeForce RTX 2060 (NVIDIA) | uma: 0 | fp16: 1\n"
              "ggml_vulkan: 1 = AMD Radeon Graphics (RADV RENOIR) | uma: 1 | fp16: 1\n"
              "Available devices:\n"
              "  Vulkan0: NVIDIA GeForce RTX 2060 (6144 MiB, 5711 MiB free)\n"
              "  Vulkan1: AMD Radeon Graphics (RADV RENOIR) (15724 MiB, 15000 MiB free)\n")
    devices = engine.parse_devices(listed)
    assert [(d["name"], d["built_in"]) for d in devices] == [("NVIDIA GeForce RTX 2060", False), ("AMD Radeon Graphics (RADV RENOIR)", True)]
    ram = 32 * 1024 ** 3
    rec = catalog.recommend_with_card(ram, devices)
    assert (rec["accel"], rec["model"], rec["card"]) == ("vulkan", "qwen3.5-4b", "NVIDIA GeForce RTX 2060")  # 9B doesn't fit 6 GB
    big = [dict(devices[0], name="Big card", total_mib=12288, free_mib=11800)]
    assert catalog.recommend_with_card(ram, big)["model"] == "qwen3.5-9b"
    # Without -v details: a chip reporting most of the computer's memory is taken as built in.
    plain = engine.parse_devices("Available devices:\n  Vulkan0: AMD Radeon Graphics (15724 MiB, 15000 MiB free)\n")
    assert plain[0]["built_in"] is None and catalog.recommend_with_card(ram, plain)["accel"] == "cpu"
    assert catalog.recommend_with_card(ram, [])["accel"] == "cpu"
    soft = engine.parse_devices("Available devices:\n  Vulkan0: llvmpipe (LLVM 19.1.1, 256 bits) (32000 MiB, 32000 MiB free)\n")
    assert soft[0]["software"] and catalog.recommend_with_card(64 * 1024 ** 3, soft)["accel"] == "cpu"


def test_diagnostics_file_has_no_keys_or_personal_data(app_client, monkeypatch, tmp_path):
    import zipfile
    from jobs_core import build_info, diagnostics
    c = app_client
    monkeypatch.setattr(build_info, "load", lambda: {"built": "2026-11-25T10:00:00+00:00", "test_build": True, "days": 30})
    monkeypatch.setattr(diagnostics, "downloads_folder", lambda fallback: tmp_path)
    c.put("/api/ai", json={"provider": "openrouter", "model": "vendor/small"})
    c.put("/api/ai/key", json={"provider": "openrouter", "key": "sk-or-SECRET-123"})
    c.put("/api/profile", json={"name": "Ana Testerson", "skills": ["SIEM"]})
    r = c.post("/api/diagnostics")
    assert r.status_code == 200
    with zipfile.ZipFile(r.json()["path"]) as z:
        names = z.namelist()
        text = "".join(z.read(n).decode("utf-8", "replace") for n in names)
    assert "info.json" in names and "README.txt" in names
    assert "sk-or-SECRET" not in text and "Ana Testerson" not in text
    with zipfile.ZipFile(r.json()["path"]) as z:
        info = json.loads(z.read("info.json"))
    assert info["ai"]["provider"] == "openrouter" and info["ai"]["keys_saved_for"] == ["openrouter"]


def test_cloudflare_address_includes_the_account_id(app_client):
    c = app_client
    assert c.put("/api/ai", json={"cloudflare_account": "not-an-id"}).status_code == 400
    c.put("/api/ai", json={"provider": "cloudflare", "model": "@cf/meta/llama-3.1-8b-instruct"})
    c.put("/api/ai/key", json={"provider": "cloudflare", "key": "cf-token"})
    r = c.post("/api/ai/read-ad", json={"text": selftest.CASES[0]["ad"]})
    assert r.json()["code"] == "account" and "account ID" in r.json()["detail"]  # no account yet
    assert c.put("/api/ai", json={"cloudflare_account": "0123456789ABCDEF0123456789abcdef"}).status_code == 200
    cfg = c.get("/api/ai").json()["config"]
    assert service._base_url(cfg, "cloudflare") == \
        "https://api.cloudflare.com/client/v4/accounts/0123456789abcdef0123456789abcdef/ai/v1"


def test_cloudflare_model_list_reads_its_model_search():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"success": True, "result": [
            {"name": "@cf/meta/llama-3.1-8b-instruct", "task": {"name": "Text Generation"}}, {"id": "x"}]})
    t = Target("cloudflare", "openai", "https://api.cloudflare.com/client/v4/accounts/abc/ai/v1", "", "tok", True)
    models = providers.list_models(t, httpx.Client(transport=httpx.MockTransport(handler)))
    assert models == [{"id": "@cf/meta/llama-3.1-8b-instruct", "name": "@cf/meta/llama-3.1-8b-instruct"}]
    assert seen["url"].startswith("https://api.cloudflare.com/client/v4/accounts/abc/ai/models/search?")


def test_several_requirements_on_one_ad_line_are_all_kept():
    """"Windows 10/11, redes TCP/IP e Active Directory" is three requirements (only the first
    was kept); the same requirement twice from one line is still kept once."""
    from jobs_core.ai import read_ad
    ad = read_ad.Ad("Requisitos\n- Conhecimentos de Windows 10/11, redes TCP/IP e Active Directory\n- Carta de condução")
    line = "Conhecimentos de Windows 10/11, redes TCP/IP e Active Directory"
    items = [{"text": "Windows 10/11", "kind": "skill", "quote": line},
             {"text": "Redes TCP/IP", "kind": "skill", "quote": line},
             {"text": "Active Directory", "kind": "skill", "quote": line},
             {"text": "Conhecimentos de Active Directory", "kind": "skill", "quote": line},   # the same again
             {"text": "Carta de condução", "kind": "other", "quote": "Carta de condução"}]
    kept = read_ad._check_items(items, ad, "requirements", [], keep_kind=True)
    assert [i["text"] for i in kept] == ["Windows 10/11", "Redes TCP/IP", "Active Directory", "Carta de condução"]
    assert read_ad._unique(["Linux", "Splunk", "linux", "Python"]) == ["Linux", "Splunk", "Python"]


def test_json_is_found_around_reasoning_and_chatter():
    """Taking the first "{" to the last "}" failed on reasoning models (<think> with braces) and on
    words after the JSON that hold braces: every task failed with such models."""
    from jobs_core.ai.providers import extract_json
    good = '{"kind": "interview", "quote": "We would like {to talk}"}'
    want = {"kind": "interview", "quote": "We would like {to talk}"}
    for text in [good, "Sure!\n```json\n" + good + "\n```\nFields like {value} come from the text.",
                 '<think>They want {"kind": ...} so {"kind": "other"}</think>\n' + good,
                 'answer is {"kind": "x"}</think>' + good, 'Example: {"kind": "other"} Answer: ' + good]:
        assert extract_json(text, ["kind", "quote"]) == want, text
    assert extract_json('{"items": [{"id": "R1"}]}', ["items"]) == {"items": [{"id": "R1"}]}
    for bad, code in (('{"kind": "interv', "format"), ("no json", "format")):
        with pytest.raises(AIError) as e:
            extract_json(bad, ["kind"])
        assert e.value.code == code


def test_words_the_ad_does_not_have_are_not_kept():
    """A real quote with made-up words in the AI's own text: the ad's words are used instead."""
    from jobs_core.ai import read_ad
    ad = read_ad.Ad("Requirements\n- Python scripting\n- Inglês técnico\nContrato sem termo, 3 dias no escritório")
    removed = []
    items = [{"text": "Python scripting; cut costs by 45% at Zorbatech", "kind": "skill", "quote": "Python scripting"},
             {"text": "Technical English", "kind": "language", "quote": "Inglês técnico"}]
    kept = read_ad._check_items(items, ad, "requirements", removed, keep_kind=True)
    assert [i["text"] for i in kept] == ["Python scripting", "Technical English"]
    assert removed[0]["reason"] == "added_words"
    assert read_ad._check_fact("contract", {"value": "Permanent, 3 days in the office", "quote": "Contrato sem termo, 3 dias no escritório"}, ad) \
        == ({"value": "Permanent, 3 days in the office", "quote": "Contrato sem termo, 3 dias no escritório"}, None)
    item, reason = read_ad._check_fact("contract", {"value": "Permanent at Zorbatech", "quote": "Contrato sem termo"}, ad)
    assert item == {"value": "Contrato sem termo", "quote": "Contrato sem termo"} and reason == "added_words"



def test_a_running_ai_task_can_be_cancelled():
    """There was no way to stop an AI task once it started."""
    import threading
    from jobs_core.ai import service
    gate, jobs = threading.Event(), service.Jobs()

    def fn(job):
        gate.wait(5)
        if job.get("cancelled"):
            raise service.Cancelled()
        return "result"
    j = jobs.start("ask", fn)
    assert jobs.cancel(j["id"])["state"] == "cancelled" and not jobs.busy()   # free for the next task at once
    gate.set()
    time.sleep(0.2)
    assert jobs.get(j["id"])["state"] == "cancelled" and jobs.get(j["id"])["result"] is None



def test_a_reloaded_page_finds_the_running_task():
    """After a reload the job page said "not read yet" while the ad was still being read."""
    import threading
    from jobs_core.ai import service
    gate, jobs = threading.Event(), service.Jobs()
    j = jobs.start("read_ad", lambda job: gate.wait(5), about=7)
    assert jobs.running()["id"] == j["id"] and jobs.running()["about"] == 7
    gate.set()
    time.sleep(0.2)
    assert jobs.running() is None


def test_cv_translation_keeps_every_fact():
    """CV lines into the other language: a line losing a number, a tool or a placeholder keeps
    its own wording; numbering copied back by the AI is removed."""
    from jobs_core.ai import translate_cv

    class T:
        provider, model = "fake", "m"
    lines = ["Mantive a linha 2 a funcionar com SCADA e Siemens S7", "Reduzi paragens em [%]", "Atendimento ao cliente"]
    answers = [{"lines": ["1. Kept line 2 running with SCADA and Siemens S7", "Cut downtime by 30%", "Customer service"]}]
    import jobs_core.ai.translate_cv as mod
    orig = mod.complete_json
    mod.complete_json = lambda *a, **k: (answers[0], "{}")
    try:
        out = translate_cv.run(T(), lines, "en")["lines"]
    finally:
        mod.complete_json = orig
    assert out[0]["line"] == "Kept line 2 running with SCADA and Siemens S7"
    assert out[1]["line"] is None and out[1]["dropped"] in ("lost_fact", "new_number")   # [%] became an invented 30%
    assert out[2]["line"] == "Customer service"
    assert translate_cv.check("Usei PowerShell", "Used Powershell") == "lost_fact"
