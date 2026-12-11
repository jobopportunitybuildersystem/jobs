# SPDX-License-Identifier: AGPL-3.0-or-later
"""Speaking answers: the recording check, the call to the speech engine, nothing offered unverified."""

import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from test_ai import app_client  # noqa: F401  (fixture)

from jobs_core import speech
from jobs_core.ai.engine import EngineError


def wav(rate=16000, channels=1, bits=16, seconds=1.0):
    n = int(rate * seconds) * channels * bits // 8
    return (b"RIFF" + struct.pack("<I", 36 + n) + b"WAVE" + b"fmt " + struct.pack("<IHHIIHH", 16, 1, channels, rate,
            rate * channels * bits // 8, channels * bits // 8, bits) + b"data" + struct.pack("<I", n) + b"\0" * n)


def test_only_the_windows_recording_format():
    speech.check_wav(wav())
    for bad in (wav(rate=44100), wav(channels=2), wav(bits=8), b"OggS" + b"\0" * 60):
        with pytest.raises(EngineError):
            speech.check_wav(bad)
    with pytest.raises(EngineError, match="too long"):
        speech.check_wav(b"\0" * (speech.MAX_WAV + 1))


def test_models_need_published_size_and_checksum(monkeypatch):
    monkeypatch.setitem(speech.MODELS, "small", {"file": "ggml-small-q5_1.bin", "size": 0, "sha256": ""})
    assert not speech.offered("small")
    with pytest.raises(EngineError, match="isn't offered"):
        speech.DOWNLOADS.start("small")


def test_transcribe_calls_the_engine(tmp_path, monkeypatch):
    exe = tmp_path / "whisper-cli"
    exe.write_text("")
    monkeypatch.setattr(speech, "binary", lambda: exe)
    monkeypatch.setattr(speech, "model_path", lambda m: tmp_path / f"{m}.bin")
    with pytest.raises(EngineError, match="Download a speech model"):
        speech.transcribe(wav(), "pt")
    (tmp_path / "base.bin").write_bytes(b"x")
    (tmp_path / "base.bin.ok").write_text("abc")
    calls = []

    def engine(heard, text):
        """A stand-in engine that "hears" a language: it writes it to the .json file, like whisper-cli -oj."""
        def runner(cmd, **kw):
            calls.append(cmd[cmd.index("-l") + 1])
            Path(cmd[cmd.index("-of") + 1] + ".json").write_text(json.dumps({"result": {"language": heard}}))
            return subprocess.CompletedProcess(cmd, 0, text, b"")
        return runner

    # Portuguese answer in the Portuguese app: heard as Portuguese, one pass.
    assert speech.transcribe(wav(), "pt", runner=engine("pt", b" Eu reiniciei o servidor.\n[BLANK_AUDIO]\n e voltou a funcionar.\n")) \
        == "Eu reiniciei o servidor. e voltou a funcionar."
    assert calls == ["auto"]
    # An English answer in the Portuguese app (an English interview) stays English: the Linux app test
    # found it turned into a made-up Portuguese "translation" when the app's language was forced.
    calls.clear()
    assert speech.transcribe(wav(), "pt", runner=engine("en", b" And so my fellow Americans\n")) == "And so my fellow Americans"
    assert calls == ["auto"]
    # Heard as a neighbour language (Spanish): read again in the app's language.
    calls.clear()
    speech.transcribe(wav(), "pt", runner=engine("es", b" Eu reiniciei"))
    assert calls == ["auto", "pt"]
    with pytest.raises(EngineError, match="stopped with an error"):
        speech.transcribe(wav(), "en", runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, b"", b"bad model"))


def test_routes(app_client, monkeypatch):
    c = app_client
    st = c.get("/api/speech").json()
    assert set(st) >= {"engine", "models", "ready", "download"} and [m["id"] for m in st["models"]] == ["small", "base"]
    assert c.post("/api/speech/transcribe", json={"data": "not base64!"}).status_code == 400
    monkeypatch.setattr(speech, "binary", lambda: None)
    import base64
    r = c.post("/api/speech/transcribe", json={"data": base64.b64encode(wav()).decode()})
    assert r.status_code >= 400 and "isn't part of this build" in r.text
