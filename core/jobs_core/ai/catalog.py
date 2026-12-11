# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the "AI on this computer" option downloads, pinned to exact files.

Nothing here is fetched from a "latest" link. Every file has a fixed address, its exact
size in bytes and its SHA-256, and the app refuses a download that doesn't match.

Engine: llama.cpp (MIT licence), build b12359 = release v1.0.0, commit b1b770d90d94.
  The sizes and SHA-256 values below are the "digest" GitHub shows for each release file.
  (The Linux x64 CPU file was also downloaded and checked by hand when this was written.)
  The Linux builds are made on Ubuntu 22.04, so they run on most current Linux systems.

Models: Qwen3.5 small models (Apache-2.0 licence) in the GGUF format, "Q4_K_M" size,
  pinned to one commit of their Hugging Face repository. The SHA-256 values are the
  ones Hugging Face lists for each file at that commit.

To move to newer files: change the values here, then run the "AI smoke test" job in CI,
which downloads the engine and the smallest model, checks them and runs the self-test.
"""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import asdict, dataclass

ENGINE_TAG = "b12359"
ENGINE_VERSION = "1.0.0"
ENGINE_COMMIT = "b1b770d90d94cad9e9ea5b993bdbc383a522fb28"
_GH = f"https://github.com/ggml-org/llama.cpp/releases/download/{ENGINE_TAG}/"


@dataclass(frozen=True)
class FileSpec:
    name: str      # file name on disk
    url: str
    size: int      # bytes
    sha256: str


def _engine(name: str, size: int, sha256: str) -> FileSpec:
    return FileSpec(name, _GH + name, size, sha256)


# (platform, how it computes) -> the files to download, unpacked in this order into one folder.
# "cpu" works on every computer. "vulkan" can also use the graphics card (AMD, Intel or
# NVIDIA) through Vulkan; the Linux Vulkan file contains the CPU parts too.
ENGINES: dict[tuple[str, str], list[FileSpec]] = {
    ("linux-x64", "cpu"): [_engine("llama-b12359-bin-ubuntu-x64.tar.gz", 23311084,
                                   "0bc1f091e8916102b6d8f2cf944233a620e90a0f856c72d0ce41150c65c2e72e")],
    ("linux-x64", "vulkan"): [_engine("llama-b12359-bin-ubuntu-vulkan-x64.tar.gz", 36153377,
                                      "19b60f00395a3f4954e46a5037695bc1d843404fc9d3124f82a612ecd8fbe9f0")],
    ("linux-arm64", "cpu"): [_engine("llama-b12359-bin-ubuntu-arm64.tar.gz", 18949862,
                                     "dc7aa17a67884619b7223870aca9fd6addbc01717713b04a714add1c31137359")],
    ("windows-x64", "cpu"): [_engine("llama-b12359-bin-win-cpu-x64.zip", 25097509,
                                     "837c1655e87df3b66989f4be33a792a1399c785bf259038dc75c900096683e69")],
    # The Windows Vulkan file may hold only the graphics part, so the CPU file goes first.
    ("windows-x64", "vulkan"): [
        _engine("llama-b12359-bin-win-cpu-x64.zip", 25097509,
                "837c1655e87df3b66989f4be33a792a1399c785bf259038dc75c900096683e69"),
        _engine("llama-b12359-bin-win-vulkan-x64.zip", 38090643,
                "e8d18c6e4210cca87e7307c2ea78363ac8d158e4e1397358ec96ab70b53a0d5e")],
}


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str           # shown to the user
    params: str          # model size in parameters, e.g. "4B"
    min_ram_gb: int      # below this the computer will struggle
    tier: str            # "light" | "standard" | "strong"
    licence: str
    repo: str            # Hugging Face repository
    revision: str        # exact commit in that repository
    file: FileSpec


def _hf(repo: str, revision: str, name: str, size: int, sha256: str) -> FileSpec:
    return FileSpec(name, f"https://huggingface.co/{repo}/resolve/{revision}/{name}", size, sha256)


MODELS: list[ModelSpec] = [
    ModelSpec("qwen3.5-2b", "Qwen3.5 2B", "2B", 8, "light", "Apache-2.0",
              "unsloth/Qwen3.5-2B-GGUF", "f6d5376be1edb4d416d56da11e5397a961aca8ae",
              _hf("unsloth/Qwen3.5-2B-GGUF", "f6d5376be1edb4d416d56da11e5397a961aca8ae",
                  "Qwen3.5-2B-Q4_K_M.gguf", 1280835840,
                  "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223")),
    ModelSpec("qwen3.5-4b", "Qwen3.5 4B", "4B", 16, "standard", "Apache-2.0",
              "ggml-org/Qwen3.5-4B-GGUF", "8d43d974efc48399cb58957ad49c8b26bf5a109c",
              _hf("ggml-org/Qwen3.5-4B-GGUF", "8d43d974efc48399cb58957ad49c8b26bf5a109c",
                  "Qwen3.5-4B-Q4_K_M.gguf", 3032091584,
                  "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14")),
    ModelSpec("qwen3.5-9b", "Qwen3.5 9B", "9B", 32, "strong", "Apache-2.0",
              "unsloth/Qwen3.5-9B-GGUF", "3885219b6810b007914f3a7950a8d1b469d598a5",
              _hf("unsloth/Qwen3.5-9B-GGUF", "3885219b6810b007914f3a7950a8d1b469d598a5",
                  "Qwen3.5-9B-Q4_K_M.gguf", 5680522464,
                  "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8")),
]
MODEL_BY_ID = {m.id: m for m in MODELS}


def platform_key() -> str | None:
    """"linux-x64", "linux-arm64", "windows-x64", or None when there is no engine for this system."""
    machine = platform.machine().lower()
    arch = "x64" if machine in ("x86_64", "amd64") else "arm64" if machine in ("aarch64", "arm64") else machine
    if sys.platform.startswith("linux"):
        key = f"linux-{arch}"
    elif sys.platform == "win32":
        key = f"windows-{arch}"
    else:
        return None  # macOS isn't supported yet
    return key if any(k[0] == key for k in ENGINES) else None


# ---------------------------------------------------------------------------
# The computer's memory, to suggest a model that will run well
# ---------------------------------------------------------------------------

def total_ram_bytes() -> int | None:
    """Total memory in bytes, or None if it can't be read."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):  # MEMORYSTATUSEX from the Windows API
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys)
            return None
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024  # the value is in kB
    except (OSError, ValueError, AttributeError):
        return None
    return None


def recommend(ram_bytes: int | None) -> str:
    """The model id to suggest for this much memory.

    The bar from the spec: a moderate computer with 16 GB and no gaming graphics card gets
    the standard 4B model. Smaller computers get the light model (with a warning in the UI).
    The 9B model is never the default: on a computer without a graphics card it is slow."""
    if ram_bytes is None:
        return "qwen3.5-2b"
    gb = ram_bytes / 1024 ** 3
    # Memory is often reported a little under the label (e.g. 15.4 for "16 GB").
    return "qwen3.5-4b" if gb >= 14 else "qwen3.5-2b"


GPU_HEADROOM_MIB = 1200  # beyond the model file: its working memory and what the screen itself uses


def recommend_with_card(ram_bytes: int | None, devices: list[dict]) -> dict:
    """With a separate graphics card: "Graphics card" and the biggest model that fits in the
    card's free memory with room to spare (the 9B model too, when it fits). Otherwise: the
    processor and the model for this computer's memory, as recommend()."""
    ram_mib = (ram_bytes or 0) / 1024 ** 2

    def built_in(d):
        if d["built_in"] is not None:  # llama.cpp said so
            return d["built_in"]
        name = d["name"].lower()
        if any(w in name for w in ("geforce", "rtx", "gtx", "quadro", "radeon rx", "radeon pro", "arc(tm) a", "arc a", "arc(tm) b", "arc b")):
            return False
        if any(w in name for w in ("radeon graphics", "vega", "uhd", "iris", "intel(r) graphics", "apple")):
            return True
        # Otherwise: a chip built into the processor shares the computer's memory, so it reports a lot.
        return bool(ram_mib) and d["total_mib"] >= 0.4 * ram_mib

    cards = [d for d in devices if not d["software"] and not built_in(d)]
    if cards:
        card = max(cards, key=lambda d: d["free_mib"])
        fits = [m for m in MODELS if m.file.size / 1024 ** 2 + GPU_HEADROOM_MIB <= card["free_mib"]]
        if fits:
            best = max(fits, key=lambda m: m.file.size)
            return {"accel": "vulkan", "model": best.id, "card": card["name"],
                    "card_gb": round(card["total_mib"] / 1024, 1)}
        return {"accel": "cpu", "model": recommend(ram_bytes), "card": card["name"],
                "card_gb": round(card["total_mib"] / 1024, 1), "too_small": True}
    return {"accel": "cpu", "model": recommend(ram_bytes), "card": None}


def hardware() -> dict:
    ram = total_ram_bytes()
    return {
        "platform": platform_key(),
        "ram_gb": round(ram / 1024 ** 3, 1) if ram else None,
        "cpu_threads": os.cpu_count() or 1,
        "recommended": recommend(ram),
        "too_small": bool(ram and ram / 1024 ** 3 < 7),
    }


def describe() -> dict:
    """Everything the setup screen needs to show sizes before anything is downloaded."""
    key = platform_key()
    engines = {accel: {"bytes": sum(f.size for f in files), "files": [f.name for f in files]}
               for (plat, accel), files in ENGINES.items() if plat == key}
    return {"engine": {"version": ENGINE_VERSION, "tag": ENGINE_TAG, "licence": "MIT", "options": engines},
            "models": [{**{k: v for k, v in asdict(m).items() if k != "file"}, "bytes": m.file.size}
                       for m in MODELS]}
