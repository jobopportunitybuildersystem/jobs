# Third-party software

J.O.B.S. bundles the libraries below in its installers. All are compatible with AGPL-3.0-or-later. Full license texts will be shipped inside the installers before the first public release (release milestone); this list is the working record.

| Component | Used for | License (as declared by the package) |
| --- | --- | --- |
| [SQLCipher](https://www.zetetic.net/sqlcipher/) (Community Edition), via [sqlcipher3](https://github.com/coleifer/sqlcipher3) | Encrypted database | SQLCipher: BSD-style (Zetetic); sqlcipher3 wrapper: zlib |
| [python-fido2](https://github.com/Yubico/python-fido2) | Security keys, Windows Hello | BSD-2-Clause; includes parts under Apache-2.0 and the Public Suffix List under MPL-2.0 |
| [FastAPI](https://github.com/fastapi/fastapi), [Pydantic](https://github.com/pydantic/pydantic) | Local API | MIT |
| [Uvicorn](https://github.com/encode/uvicorn), [Starlette](https://github.com/encode/starlette) | Local web server | BSD-3-Clause |
| [argon2-cffi](https://github.com/hynek/argon2-cffi) | Password stretching (Argon2id) | MIT |
| [cryptography](https://github.com/pyca/cryptography) | AES-256-GCM, HKDF | Apache-2.0 OR BSD-3-Clause |
| [PyOTP](https://github.com/pyauth/pyotp) | Authenticator codes (TOTP) | MIT |
| [segno](https://github.com/heuer/segno) | QR code for the authenticator app | BSD-3-Clause |
| [PyInstaller](https://pyinstaller.org/) | Bundles the core into one program | GPL-2.0-or-later with a bootloader exception that allows bundling any program |
| [Tauri](https://tauri.app/) and its plugins | Desktop shell | MIT OR Apache-2.0 |
| [webkit2gtk-rs](https://github.com/tauri-apps/webkit2gtk-rs) (Linux) | Lets the window answer WebKitGTK's microphone request (spoken answers) | MIT |
| [HTTPX](https://github.com/encode/httpx) | Reading job pages, talking to AI services, downloads | BSD-3-Clause |
| [pypdf](https://github.com/py-pdf/pypdf) | Europass PDF import | BSD-3-Clause |
| [PyJWT](https://github.com/jpadilla/pyjwt) | Checking the ChatGPT sign-in token | MIT |
| [pyspellchecker](https://github.com/barrust/pyspellchecker) | CV review: spelling (Portuguese, English) | MIT; its word lists are derived from OpenSubtitles via [FrequencyWords](https://github.com/hermitdave/FrequencyWords) (Hermit Dave), CC BY-SA 4.0 — to confirm in the licence review before release |
| [python-docx](https://github.com/python-openxml/python-docx), [lxml](https://lxml.de/) | CV builder: Word files | MIT; BSD-3-Clause |
| [ReportLab](https://www.reportlab.com/opensource/) | CV builder: PDF files | BSD-3-Clause |
| [Carlito](https://github.com/googlefonts/carlito) | Lettering of the CVs the app makes | SIL Open Font License 1.1 (text in core/jobs_core/cv_fonts) |
| [Press Start 2P](https://fonts.google.com/specimen/Press+Start+2P), [Pixelify Sans](https://fonts.google.com/specimen/Pixelify+Sans), [Atkinson Hyperlegible Next](https://github.com/googlefonts/atkinson-hyperlegible-next) | Pixel lettering; "easy to read" lettering | SIL Open Font License 1.1 (texts in core/jobs_core/ui/fonts) |

## Downloaded only when the user picks "AI on this computer" (not in the installers)

| Component | Used for | License |
| --- | --- | --- |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) release b12359 (v1.0.0) | Runs the AI model on the user's computer | MIT |
| [whisper.cpp](https://github.com/ggml-org/whisper.cpp) v1.9.6, built by our CI and packed inside the core | Turns spoken answers into text on the user's computer (practice interview) | MIT |
| [Whisper](https://github.com/openai/whisper) speech models in whisper.cpp's form ([ggerganov/whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp)), downloaded only if the user chooses | The speech model | MIT |
| [Qwen3.5](https://huggingface.co/Qwen/Qwen3.5-4B) 2B / 4B / 9B in GGUF form ([unsloth](https://huggingface.co/unsloth) and [ggml-org](https://huggingface.co/ggml-org) conversions) | The local AI model | Apache-2.0 |

These files are fetched from their publishers at pinned addresses and checked against fixed SHA-256 values
(see `core/jobs_core/ai/catalog.py`). The setup screen shows each licence before the download.

To check before the public release: which crypto library the sqlcipher3 wheels link on each OS, and the exact notices each one requires.
