# SPDX-License-Identifier: AGPL-3.0-or-later
"""Speaking answers (practice interview): speech to text on this computer, nothing sent anywhere.

The engine is whisper.cpp (MIT), built by our CI from a pinned release and shipped inside the core
(packaging/build_sidecar.py). The model (OpenAI's Whisper weights, MIT, in whisper.cpp's format) is
downloaded only if the user chooses it, checked by size and SHA-256 like the local AI's files.

The window records the microphone itself and sends a WAV (16 kHz, mono, 16-bit), so no audio converter
is needed. Tiago's choice (27 Nov 2026): spoken + typed answers, the speech engine on the computer.
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .ai import catalog, engine
from .ai.engine import EngineError

ENGINE_TAG = "v1.9.6"  # whisper.cpp release built by CI (.github/workflows/ci.yml)
BASE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/"
# Multilingual models (Portuguese and English). Size and SHA-256 as Hugging Face's API publishes them,
# read by our CI's "Speech engine check" step on 27 Nov 2026 (never typed from memory).
MODELS = {
    "small": {"file": "ggml-small-q5_1.bin", "size": 190085487,
              "sha256": "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb"},
    "base": {"file": "ggml-base-q5_1.bin", "size": 59707625,
             "sha256": "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898"},
}
MAX_WAV = 8 * 1024 * 1024           # about 4 minutes of 16 kHz mono 16-bit audio
TIMEOUT = 300                       # seconds for one answer on a slow computer


def binary() -> Path | None:
    """The whisper-cli program: inside the packed core, or (for development) JOBS_WHISPER_BIN / PATH."""
    name = "whisper-cli.exe" if sys.platform == "win32" else "whisper-cli"
    if getattr(sys, "frozen", False):
        path = Path(getattr(sys, "_MEIPASS", "")) / "whisper" / name
        return path if path.exists() else None
    env = os.environ.get("JOBS_WHISPER_BIN")
    if env and Path(env).exists():
        return Path(env)
    found = shutil.which(name)
    return Path(found) if found else None


def spec(model_id: str) -> catalog.FileSpec:
    m = MODELS[model_id]
    return catalog.FileSpec(m["file"], BASE_URL + m["file"], m["size"], m["sha256"])


def offered(model_id: str) -> bool:
    m = MODELS.get(model_id)
    return bool(m and m["size"] and m["sha256"])


def model_path(model_id: str) -> Path:
    return engine.ai_dir() / "speech" / MODELS[model_id]["file"]


def installed(model_id: str) -> bool:
    p = model_path(model_id)
    return p.exists() and p.with_name(p.name + ".ok").exists()


def status() -> dict:
    return {"engine": binary() is not None, "tag": ENGINE_TAG,
            "models": [{"id": k, "size": m["size"], "offered": offered(k), "installed": installed(k)}
                       for k, m in MODELS.items()],
            "ready": binary() is not None and any(installed(k) for k in MODELS),
            "download": DOWNLOADS.status()}


class Downloads:
    """One speech model download at a time, in the background."""

    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._cancel = False
        self.state = {"state": "idle"}

    def status(self) -> dict:
        return dict(self.state)

    def cancel(self) -> None:
        self._cancel = True

    def start(self, model_id: str, client_factory=None) -> dict:
        if model_id not in MODELS or not offered(model_id):
            raise EngineError("That speech model isn't offered yet.")
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise EngineError("A download is already running.")
            s = spec(model_id)
            dest = model_path(model_id)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(dest.parent).free < s.size + 100 * 1024 ** 2:
                raise EngineError(f"Not enough free disk space: about {s.size / 1024 ** 2 + 100:.0f} MB is needed.")
            self._cancel = False
            self.state = {"state": "downloading", "model": model_id, "total_bytes": s.size, "done_bytes": 0}

            def run():
                try:
                    client = client_factory() if client_factory else None
                    engine.download_file(s, dest, progress=lambda n: self.state.update(done_bytes=n),
                                         cancelled=lambda: self._cancel, client=client)
                    dest.with_name(dest.name + ".ok").write_text(s.sha256, encoding="ascii")
                    self.state.update(state="done", done_bytes=s.size)
                except EngineError as exc:
                    self.state.update(state="cancelled" if str(exc) == "cancelled" else "error", error=str(exc))
                except Exception as exc:  # disk full, network...: show it rather than hang
                    self.state.update(state="error", error=f"{type(exc).__name__}: {exc}")
            self._thread = threading.Thread(target=run, daemon=True)
            self._thread.start()
            return self.status()


DOWNLOADS = Downloads()


def remove(model_id: str) -> None:
    p = model_path(model_id)
    for x in (p, p.with_name(p.name + ".ok"), p.with_name(p.name + ".part")):
        x.unlink(missing_ok=True)


def check_wav(data: bytes) -> None:
    """Only what the window sends: RIFF WAV, PCM 16-bit, mono, 16 kHz, not too long."""
    if len(data) > MAX_WAV:
        raise EngineError("That recording is too long: keep answers under about 4 minutes.")
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE" or data[12:16] != b"fmt ":
        raise EngineError("That isn't a recording the app can read.")
    fmt, channels, rate = struct.unpack("<HHI", data[20:28])
    bits = struct.unpack("<H", data[34:36])[0]
    if (fmt, channels, rate, bits) != (1, 1, 16000, 16):
        raise EngineError("That isn't a recording the app can read.")


def transcribe(data: bytes, lang: str, model_id: str | None = None, runner=subprocess.run) -> str:
    """The text of a recorded answer. lang: "pt" or "en" (the app's language).

    The answer may be in the other language (practising an English interview in the Portuguese
    app), so the engine first listens for the language itself. Forcing the app's language turned an
    English answer into a made-up Portuguese "translation". If it hears something other than
    Portuguese or English (a short Portuguese answer can sound like Spanish or Galician to it), the
    answer is read again in the app's language."""
    exe = binary()
    if exe is None:
        raise EngineError("The speech engine isn't part of this build.")
    model_id = model_id or next((k for k in MODELS if installed(k)), None)
    if model_id is None or not installed(model_id):
        raise EngineError("Download a speech model first.")
    check_wav(data)
    if sys.platform != "win32" and not os.access(exe, os.X_OK):
        exe.chmod(0o755)  # the packed core may unpack it without the "run" permission
    with tempfile.TemporaryDirectory(prefix="jobs-speech-") as tmp:
        wav = Path(tmp) / "answer.wav"
        wav.write_bytes(data)
        threads = str(max(1, min(8, (os.cpu_count() or 2) - 1)))

        def run(language: str) -> tuple[subprocess.CompletedProcess, str]:
            """One pass of the engine; also returns the language it heard (from its .json output)."""
            result = Path(tmp) / "answer.json"
            result.unlink(missing_ok=True)
            cmd = [str(exe), "-m", str(model_path(model_id)), "-f", str(wav), "-l", language, "-t", threads, "-nt", "-np",
                   "-oj", "-of", str(Path(tmp) / "answer")]
            try:
                # Windows: no console window flashing up while it runs (the core itself has none).
                flags = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # CREATE_NO_WINDOW
                out = runner(cmd, capture_output=True, timeout=TIMEOUT, env=engine.engine_env(), check=False, **flags)
            except subprocess.TimeoutExpired:
                raise EngineError("Turning the recording into text took too long.") from None
            if out.returncode != 0:
                raise EngineError("The speech engine stopped with an error: " + out.stderr.decode("utf-8", "replace")[-300:])
            try:
                heard = json.loads(result.read_text("utf-8"))["result"]["language"]
            except (OSError, ValueError, KeyError, TypeError):
                heard = ""
            return out, heard

        out, heard = run("auto")
        if heard not in ("pt", "en"):
            out, _ = run(lang)
    text = " ".join(out.stdout.decode("utf-8", "replace").replace("[BLANK_AUDIO]", " ").split())
    return text.strip()
