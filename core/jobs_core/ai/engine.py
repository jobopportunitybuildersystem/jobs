# SPDX-License-Identifier: AGPL-3.0-or-later
"""The "AI on this computer" option: download the engine and a model, then run them.

* Downloads go into the app's data folder (data_dir()/ai). Each file is checked against
  the size and SHA-256 pinned in catalog.py; a file that doesn't match is deleted.
  Interrupted downloads continue where they stopped.
* The engine is llama.cpp's "llama-server". It is started only when the user has picked
  this option, listens only on 127.0.0.1 on a random port, and needs a random key that
  only this app knows, so other programs on the computer can't use it. "--offline" stops
  it from going on the internet. It is stopped when the app locks or quits.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path

import httpx

from ..paths import data_dir
from . import catalog

CHUNK = 1024 * 1024
CONTEXT_TOKENS = 8192   # room for a long job ad, the instructions and the answer
START_TIMEOUT = 240     # seconds to load a model on a slow disk


class EngineError(Exception):
    """A problem the user should see (in plain words)."""


def ai_dir() -> Path:
    path = data_dir() / "ai"
    path.mkdir(parents=True, exist_ok=True)
    return path


def engine_dir(accel: str) -> Path:
    return ai_dir() / "engine" / f"{catalog.ENGINE_TAG}-{accel}"


def model_path(model_id: str) -> Path:
    return ai_dir() / "models" / catalog.MODEL_BY_ID[model_id].file.name


def server_binary(folder: Path) -> Path | None:
    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    for path in folder.rglob(name):
        if path.is_file():
            return path
    return None


def engine_installed(accel: str) -> bool:
    marker = engine_dir(accel) / "installed.json"
    return marker.exists() and server_binary(engine_dir(accel)) is not None


def model_installed(model_id: str) -> bool:
    spec = catalog.MODEL_BY_ID[model_id].file
    path = model_path(model_id)
    marker = path.with_name(path.name + ".ok")
    return path.exists() and path.stat().st_size == spec.size and marker.exists() \
        and marker.read_text(encoding="ascii").strip() == spec.sha256


def installed() -> dict:
    return {"engines": [a for (p, a) in catalog.ENGINES if p == catalog.platform_key() and engine_installed(a)],
            "models": [m.id for m in catalog.MODELS if model_installed(m.id)]}


# ---------------------------------------------------------------------------
# Downloading
# ---------------------------------------------------------------------------

DOWNLOAD_RETRIES = 5  # breaks in a row with nothing new arriving before a download gives up


def download_file(spec: catalog.FileSpec, dest: Path, progress=None, cancelled=lambda: False,
                  client: httpx.Client | None = None, sleep=time.sleep) -> None:
    """Downloads spec.url to dest, continuing a partial download, and checks size + SHA-256.

    progress(done_bytes) is called as data arrives. A connection that breaks (common on long
    downloads: a model is over 1 GB) is picked up again where it stopped, after a short wait; it
    stopped the whole download, and the user had to press Download again, maybe several times.
    Raises EngineError on any other problem, or after DOWNLOAD_RETRIES breaks in a row with nothing
    new arriving; a file that fails the check is deleted so it is never used."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256()
    done = 0
    if part.exists() and part.stat().st_size <= spec.size:
        with part.open("rb") as fh:  # hash what we already have, then ask for the rest
            while chunk := fh.read(CHUNK):
                digest.update(chunk)
                done += len(chunk)
    else:
        part.unlink(missing_ok=True)
    own = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(30.0, read=60.0), follow_redirects=True)
    breaks = 0
    try:
        while done < spec.size:
            arrived = False
            try:
                headers = {"Range": f"bytes={done}-"} if done else {}
                with client.stream("GET", spec.url, headers=headers) as resp:
                    if resp.status_code == 200 and done:  # the server ignored the range: start over
                        digest, done = hashlib.sha256(), 0
                        part.unlink(missing_ok=True)
                    elif resp.status_code not in (200, 206):
                        raise EngineError(f"The download server answered {resp.status_code}. Try again later.")
                    if not str(resp.url).startswith("https://"):
                        raise EngineError("The download was redirected to an unsafe address, so it was stopped.")
                    with part.open("ab") as fh:
                        # Written as it arrives: iter_bytes(CHUNK) held up to 1 MB back, lost when the
                        # connection broke (and a slow line that broke often never seemed to move).
                        for chunk in resp.iter_bytes():
                            if cancelled():
                                raise EngineError("cancelled")
                            done += len(chunk)
                            if done > spec.size:
                                break
                            digest.update(chunk)
                            fh.write(chunk)
                            arrived = True
                            if progress:
                                progress(done)
                break  # the server sent all it had; the check below says if it was everything
            except httpx.HTTPError as exc:
                breaks = 1 if arrived else breaks + 1
                if breaks >= DOWNLOAD_RETRIES:
                    raise EngineError(f"The download stopped ({type(exc).__name__}). It continues where it "
                                      "stopped when you try again.") from None
                for _ in range(2 * min(2 ** breaks, 30)):  # 2, 4, 8, 16 s; a cancel still works meanwhile
                    if cancelled():
                        raise EngineError("cancelled") from None
                    sleep(0.5)
    finally:
        if own:
            client.close()
    if done != spec.size or digest.hexdigest() != spec.sha256:
        part.unlink(missing_ok=True)
        raise EngineError(f"{spec.name} didn't match its checksum, so it was deleted and not used. "
                          "Try again; if it keeps happening, tell the J.O.B.S. developers.")
    os.replace(part, dest)


def _safe_extract(archive: Path, target: Path) -> None:
    """Unpacks a .tar.gz or .zip into target, refusing anything that points outside it."""
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for name in zf.namelist():
                dest = (target / name).resolve()
                if not dest.is_relative_to(root):
                    raise EngineError("The engine package contains an unsafe file path.")
            zf.extractall(target)
    else:
        with tarfile.open(archive, "r:gz") as tf:
            if hasattr(tarfile, "data_filter"):
                # Python's "data" filter refuses absolute paths, "..", devices and links that leave target.
                tf.extractall(target, filter="data")
            else:  # older Python: check by hand
                for member in tf.getmembers():
                    dest = (target / member.name).resolve()
                    if not dest.is_relative_to(root) or member.isdev() or (
                            (member.issym() or member.islnk())
                            and not (dest.parent / member.linkname).resolve().is_relative_to(root)):
                        raise EngineError("The engine package contains an unsafe file path.")
                tf.extractall(target)


class Downloader:
    """One download job at a time, run in a background thread; the UI polls status()."""

    def __init__(self):
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel = False
        self.state = {"state": "idle"}

    def status(self) -> dict:
        return dict(self.state)

    def cancel(self) -> None:
        self._cancel = True

    def start(self, model_id: str, accel: str, client_factory=None) -> dict:
        plat = catalog.platform_key()
        if plat is None or (plat, accel) not in catalog.ENGINES:
            raise EngineError("There is no AI engine for this computer's system yet.")
        if model_id is not None and model_id not in catalog.MODEL_BY_ID:
            raise EngineError("Unknown model.")  # None: the engine only (to check the graphics card)
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise EngineError("A download is already running.")
            files = [] if engine_installed(accel) else list(catalog.ENGINES[(plat, accel)])
            model = catalog.MODEL_BY_ID[model_id].file if model_id else None
            if model_id and not model_installed(model_id):
                files.append(model)
            total = sum(f.size for f in files)
            # Room for the files plus unpacking the engine (about three times its packed size).
            need = total + sum(2 * f.size for f in files if f is not model) + 200 * 1024 ** 2
            if shutil.disk_usage(ai_dir()).free < need:
                raise EngineError(f"Not enough free disk space: about {need / 1024 ** 3:.1f} GB is needed.")
            self._cancel = False
            self.state = {"state": "downloading", "model": model_id, "accel": accel,
                          "total_bytes": total, "done_bytes": 0, "file": ""}
            self._thread = threading.Thread(target=self._run, args=(files, model_id, accel, client_factory),
                                            daemon=True)
            self._thread.start()
            return self.status()

    def _run(self, files, model_id, accel, client_factory) -> None:
        base = 0
        try:
            client = client_factory() if client_factory else None
            for spec in files:
                self.state["file"] = spec.name
                is_model = spec.name.endswith(".gguf")
                dest = model_path(model_id) if is_model else ai_dir() / "downloads" / spec.name
                download_file(spec, dest, progress=lambda n, b=base: self.state.update(done_bytes=b + n),
                              cancelled=lambda: self._cancel, client=client)
                base += spec.size
                if is_model:
                    dest.with_name(dest.name + ".ok").write_text(spec.sha256, encoding="ascii")
            engine_files = [f for f in files if not f.name.endswith(".gguf")]
            if engine_files:
                self.state["state"] = "unpacking"
                folder = engine_dir(accel)
                tmp = folder.with_name(folder.name + ".tmp")
                shutil.rmtree(tmp, ignore_errors=True)
                for spec in engine_files:
                    _safe_extract(ai_dir() / "downloads" / spec.name, tmp)
                binary = server_binary(tmp)
                if binary is None:
                    raise EngineError("The engine package has no llama-server program in it.")
                if sys.platform != "win32":
                    binary.chmod(0o755)
                (tmp / "installed.json").write_text(json.dumps(
                    {"tag": catalog.ENGINE_TAG, "accel": accel, "files": [f.sha256 for f in engine_files]}),
                    encoding="utf-8")
                shutil.rmtree(folder, ignore_errors=True)
                os.replace(tmp, folder)
                for spec in engine_files:  # the packed files aren't needed any more
                    (ai_dir() / "downloads" / spec.name).unlink(missing_ok=True)
            self.state.update(state="done", done_bytes=self.state["total_bytes"])
        except EngineError as exc:
            self.state.update(state="cancelled" if str(exc) == "cancelled" else "error", error=str(exc))
        except Exception as exc:  # disk full, permissions...: show it rather than hang
            self.state.update(state="error", error=f"{type(exc).__name__}: {exc}")


def remove_model(model_id: str) -> None:
    path = model_path(model_id)
    for p in (path, path.with_name(path.name + ".ok"), path.with_name(path.name + ".part")):
        p.unlink(missing_ok=True)


def remove_engines() -> None:
    shutil.rmtree(ai_dir() / "engine", ignore_errors=True)
    shutil.rmtree(ai_dir() / "downloads", ignore_errors=True)


# ---------------------------------------------------------------------------
# Running llama-server
# ---------------------------------------------------------------------------

def engine_env() -> dict:
    """The environment for llama-server: the user's own, without the app bundle's library folders.

    A packed app (PyInstaller for the core, an AppImage for the window) puts its own libraries
    first on LD_LIBRARY_PATH. Inherited by llama-server, they can stop the graphics driver from
    loading, and the AI then quietly runs on the processor. PyInstaller keeps the user's original
    value in LD_LIBRARY_PATH_ORIG (absent when there was none)."""
    env = dict(os.environ)
    if not sys.platform.startswith("linux"):
        return env
    orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
    value = (orig or "") if getattr(sys, "frozen", False) else env.get("LD_LIBRARY_PATH", "")
    bundles = [os.path.realpath(b) for b in (getattr(sys, "_MEIPASS", None), env.get("APPDIR")) if b]
    keep = [p for p in value.split(":")  # Linux list separator (also when tests run elsewhere)
            if p and not any(os.path.realpath(p).startswith(b) for b in bundles)]
    if keep:
        env["LD_LIBRARY_PATH"] = ":".join(keep)
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


# What llama.cpp writes when it loads a model (engine.log), and in its device list.
_USING = re.compile(r"using device \S+ \((.+?)\) \(.*?\) - (\d+) MiB free")
_OFFLOADED = re.compile(r"offloaded (\d+)/(\d+) layers to GPU")
_LISTED = re.compile(r"^\s+(\S+): (.+) \((\d+) MiB, (\d+) MiB free\)\s*$", re.M)
_UMA = re.compile(r"ggml_vulkan: (\d+) = .*?\| uma: (\d)")  # only in detailed (-v) output


def read_ran_on(log: str, accel: str) -> dict:
    """Which chip runs the AI, from llama.cpp's own start-up messages: the graphics chips it
    put the model on, and how many of the model's layers went there."""
    off = _OFFLOADED.search(log)
    return {"accel": accel, "vulkan": "loaded Vulkan backend" in log,
            "devices": [name for name, _free in _USING.findall(log)],
            "layers": [int(off[1]), int(off[2])] if off else None}


def list_devices() -> list[dict]:
    """The graphics chips llama.cpp can use, with their memory (needs the graphics engine).
    "built_in" is True/False when llama.cpp says so (shared memory = built into the processor),
    None when it doesn't; "software" marks Vulkan drivers that really run on the processor."""
    binary = server_binary(engine_dir("vulkan"))
    if binary is None:
        raise EngineError("The graphics engine isn't downloaded yet.")
    flags = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
    try:
        out = subprocess.run([str(binary), "-v", "--list-devices"], cwd=binary.parent, env=engine_env(),
                             capture_output=True, text=True, timeout=60, **flags)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EngineError(f"Couldn't check the graphics card: {exc}") from None
    return parse_devices(out.stdout + "\n" + out.stderr)


def parse_devices(text: str) -> list[dict]:
    uma = {int(i): flag == "1" for i, flag in _UMA.findall(text)}
    found = []
    for dev_id, desc, total, free in _LISTED.findall(text):
        num = re.search(r"(\d+)$", dev_id)
        found.append({"id": dev_id, "name": desc.strip(), "total_mib": int(total), "free_mib": int(free),
                      "built_in": uma.get(int(num[1])) if num and dev_id.startswith("Vulkan") else None,
                      "software": any(w in desc.lower() for w in ("llvmpipe", "lavapipe", "swiftshader"))})
    return found


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def server_command(binary: Path, model: Path, port: int, key: str, accel: str) -> list[str]:
    # No thread count: llama.cpp then uses the real processor cores itself (Linux and Windows),
    # leaving out extra "hyper-threads" and Intel's slow efficiency cores. That beats a guess
    # from os.cpu_count() (which made a 2-core test machine use only 1 thread).
    return [str(binary), "-m", str(model), "--host", "127.0.0.1", "--port", str(port),
            "--api-key", key,           # other programs on this computer can't use it
            "--offline",                # never goes on the internet
            "--no-webui",               # no chat page of its own
            "--parallel", "1",          # one request at a time: less memory
            "-c", str(CONTEXT_TOKENS),
            "--reasoning", "off",       # Qwen3.5 "thinks" by default; for short checked tasks it only slows it down
            "-ngl", "99" if accel == "vulkan" else "0"]  # put the whole model on the graphics card, or none


class LocalEngine:
    """The running llama-server, if any."""

    def __init__(self):
        self._lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.ran_on: dict | None = None  # which chip runs the AI, from the start-up messages
        self.port = 0
        self.key = ""
        self.model_id = ""
        self.accel = ""

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def ensure(self, model_id: str, accel: str) -> tuple[str, str]:
        """Starts the engine with this model if needed. Returns (base_url, key)."""
        with self._lock:
            if self.running() and self.model_id == model_id and self.accel == accel:
                return self.base_url(), self.key
            self._stop()
            if not engine_installed(accel) or not model_installed(model_id):
                raise EngineError("The AI on this computer isn't downloaded yet. Open AI setup to download it.")
            binary = server_binary(engine_dir(accel))
            self.port, self.key = _free_port(), os.urandom(24).hex()
            log = (ai_dir() / "engine.log").open("wb")
            flags = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # CREATE_NO_WINDOW
            self.proc = subprocess.Popen(
                server_command(binary, model_path(model_id), self.port, self.key, accel),
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, cwd=binary.parent,
                env=engine_env(), **flags)
            log.close()
            self.model_id, self.accel = model_id, accel
            deadline = time.monotonic() + START_TIMEOUT
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    tail = (ai_dir() / "engine.log").read_bytes()[-600:].decode("utf-8", "replace")
                    self.proc = None
                    raise EngineError("The AI engine stopped while starting. Details: " + tail.strip())
                try:
                    if httpx.get(f"http://127.0.0.1:{self.port}/health", timeout=2).status_code == 200:
                        text = (ai_dir() / "engine.log").read_bytes().decode("utf-8", "replace")
                        self.ran_on = read_ran_on(text, accel)
                        return self.base_url(), self.key
                except httpx.HTTPError:
                    pass
                time.sleep(0.5)
            self._stop()
            raise EngineError("The AI engine took too long to start.")

    def _stop(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None

    def stop(self) -> None:
        with self._lock:
            self._stop()


DOWNLOADS = Downloader()
ENGINE = LocalEngine()
atexit.register(ENGINE.stop)
