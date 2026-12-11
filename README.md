# J.O.B.S. — Job Opportunity Builder System

**A free, open-source job-search assistant that runs on your own computer.**

Looking for a job means juggling dozens of ads, applications, emails, CV versions and dates, usually across spreadsheets, notes and a crowded inbox. J.O.B.S. puts all of it in one place: it finds jobs that match what you're looking for, keeps track of every application, reads the replies in your mailbox, helps you write your CV and cover letters, and prepares you for interviews.

You can use it with an AI running on your own computer, with an online AI you choose, or with no AI at all. The AI only suggests: you see what it suggests, change it, and decide. Everything is kept on your computer in an encrypted database, nothing is sent anywhere you didn't choose, and there is no tracking of any kind.

Available in **English** and **Portuguese (Portugal)**, for **Windows** and **Linux**.

<p align="center">
  <a href="https://github.com/jobopportunitybuildersystem/jobs/releases/latest"><b>⬇ Download J.O.B.S.</b></a>
</p>

![A short tour of J.O.B.S.: the Home page, the pipeline, a job, your CV and interview prep](docs/screenshots/tour.gif)

<details>
<summary><b>More screenshots</b></summary>

| | |
|---|---|
| ![Home page with progress chart](docs/screenshots/home.png) | ![Pipeline of applications](docs/screenshots/pipeline.png) |
| ![A job's page and its history](docs/screenshots/job.png) | ![CV settings](docs/screenshots/cv.png) |

All names and jobs in the screenshots are made up.
</details>

## Download

Get the latest version from the **[Releases page](https://github.com/jobopportunitybuildersystem/jobs/releases)**: the `.exe` for Windows, or the `.deb`, `.rpm` or `.AppImage` for Linux. No account is needed, and a version keeps working for as long as you want to use it.

**Windows says "Windows protected your PC"?** That's because the app is new and not yet code-signed (signing is on its way). Click **More info**, then **Run anyway**. You can check the download is the real one on the Releases page.

**Linux:** install the `.deb` (Ubuntu, Mint, Debian) or `.rpm` (Fedora, openSUSE) by double-clicking it. Or use the `.AppImage` on any distribution: right-click it → Properties → allow running as a program, then open it.

**Questions or ideas?** Ask in **[Discussions](https://github.com/jobopportunitybuildersystem/jobs/discussions)**.

The app is new and still growing. If something doesn't work, or you'd like something it doesn't do, please **[open an issue](https://github.com/jobopportunitybuildersystem/jobs/issues/new/choose)**: fixes and new versions come from what people report.

## Features

### Getting started
* **Guided setup**: language, login, how hands-on the app should be, AI, email, job sources and notifications. Every choice shows its pros, its cons and what it means for your privacy.
* **"How hands-on?" presets**: from "you do everything" to "the app does the routine work", or customise each part (mailbox access, replies, sending, reading links).
* **Tutorial**: a short tour of the real screens, which you can see again any time.

### Your data, locked and private
* **Encrypted database** (SQLCipher) on your computer.
* **Logins**: a password, a password plus an authenticator app, a security key (such as a YubiKey or Windows Hello), or both, with a recovery key in case you lose one.
* **Lock** the app with one click.
* **Export** everything to one .zip (JSON and CSV), and **restore** it later, for example on a new computer.
* **No telemetry or analytics.** Data only goes to the AI and search services you picked, and the app shows what it sends before it sends it.

### Finding jobs
* **Sources**: company careers pages (including Greenhouse and Lever job boards), RSS and Atom feeds, and web search (your own SearXNG server or Tavily).
* **Job-alert emails** from LinkedIn, Indeed, ITJobs and Net-Empregos are read from your mailbox, with the company and place.
* **Only matching jobs** are added (by the job titles you're after), and duplicates are skipped.
* **"Your call"**: new jobs wait on the Home page for you to keep or skip.

### Tracking applications
* **Add a job** from a link or by pasting the ad.
* **Pipeline**: Saved, Applied, Replied, Interview, Offer, Closed, with each job's full history.
* **Job page**: stage, next step and its date, notes, contacts, emails, the ad, and a calendar file (.ics) for any date.
* **Home page**: what needs you now, what's waiting for a reply, coming dates with a countdown, and a progress chart.
* **Undo** for any stage change, and **close all** jobs that have had no reply for weeks in one go.
* **Import** your applications from a spreadsheet (CSV, English or Portuguese column names) or from a LinkedIn data export.

### Email
* **Gmail or any IMAP/SMTP mailbox.**
* **Read-only by design**: emails are never marked as read, moved or deleted.
* **Replies recognised** (interview, offer, rejection, a question, or not sure) and matched to the right job, which can move forward on its own, with Undo.
* **Follow-ups**: after a number of days with no reply, the app offers a polite follow-up in English or Portuguese, saved as a draft or sent, as you choose.
* **Spam folder** checked too, so a reply that landed there isn't lost (optional).

### CV and cover letters
* **Read your CV** from PDF or Word, or from a LinkedIn or Europass export.
* **Honest CV review**: in general, or against a specific job's ad, with what to fix first.
* **CV builder**: pick your own lines and make a PDF or Word file (classic, skills-first or Europass layout), in English, Portuguese or both, with an optional photo.
* **AI help with your CV**: better wording for weak lines, a draft from a short description, and translation of your lines between English and Portuguese. Each line is checked by code so no number, tool or fact is lost or invented.
* **Cover letters** for each job, built from your own facts, in the ad's language.
* **Answer bank**: your answers to the questions job forms ask, kept for reuse.

### Understanding a job
* **Reading an ad**: requirements (needed or nice to have), pay, place, remote or hybrid, warning signs and questions to ask. Every item must quote the ad, so nothing is made up.
* **Fit check**: how your profile matches the ad, and what to brush up on.
* **Ask about a job**: your questions answered from the ad and what you saved about the job.
* **Company research**: facts from the company's website and the ad, each with its source.
* **People**: the contacts for each job, with notes and the last time you spoke.

### Interviews
* **Practice interviews**: questions for the job or general ones, answered by typing or speaking. Speech-to-text runs on your computer (whisper.cpp), so nothing is sent anywhere.
* **Feedback** on each answer, and **STAR stories** (Situation, Task, Action, Result) to have your examples ready.

### Goals and wellbeing
* **Weekly goals** and a **weekly review** of what you did and what happened.
* **Time limits and rest days**: set a daily limit for time in the app and your days off; the app gently tells you when you're past the limit or on a day off.
* **Notifications** inside the app and, if you allow them, on your desktop.

### AI, your way (optional)
* **On this computer**: one click downloads a model suited to your computer's memory and runs it locally (llama.cpp).
* **Online**: Continue with ChatGPT, OpenRouter (free models marked), OpenAI, Anthropic, Google Gemini, Mistral, Groq, Cloudflare, or your own Ollama, LM Studio or any compatible server.
* **You see what's sent**: personal data never goes to an online AI without your OK, which you can take back.
* **Usage and cost** per month, a self-test to see how well your AI does, and a Cancel button on every task.

### Easy to use
* **Two looks**: the pixel style, or "Easy to read" lettering (Atkinson Hyperlegible).
* **Text size** setting, full keyboard use and screen-reader support.
* **Dates as dd/mm/yyyy** in Portuguese.

## How it is built

```
desktop/   Tauri v2 shell: starts the core, opens a window on it, stops it on exit
core/      Python core (FastAPI): all the work, the encrypted database, the web UI
docs/      Notes per milestone
```

* The core listens on `127.0.0.1` only and needs a fresh random token from the shell on every start.
* The database is SQLite encrypted with **SQLCipher**. Its random data key is unlocked by a password (Argon2id), a security key (FIDO2 PRF/hmac-secret), both, and optionally a recovery key. See `core/jobs_core/vault.py`.
* Security keys and Windows Hello are handled by the core with Yubico's `python-fido2`, because on Linux the window's web engine can't do passkeys.

## Run it from source

Core only (opens in your browser):

```bash
cd core
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m pytest -q
python -m jobs_core        # prints a link to open
```

Desktop app (needs Rust, Node 22 and, on Linux, the Tauri v2 system libraries):

```bash
pip install -e "./core[dev]" pillow
python core/packaging/build_sidecar.py
cd desktop && npm install
python make_icon.py && npx tauri icon build/icon-src.png -o src-tauri/icons
npx tauri dev
```

Installers for Linux (.rpm, .deb, .AppImage) and Windows (.exe) are built by CI for each release (`python tools/set_version.py X.Y.Z`, then a tag `vX.Y.Z`) and published on the Releases page after they pass a real-window test on both systems.

## Support the project

J.O.B.S. is free, and it stays free. It's made by one person in their spare time. If it helps you, you can support it with a coffee on **[Ko-fi](https://ko-fi.com/jobsapp)** or a monthly sponsorship on **[GitHub Sponsors](https://github.com/sponsors/jobopportunitybuildersystem)**. Reporting problems and sharing the app with people who are job hunting helps just as much.

## Security

Found a security problem? Please report it privately, as [SECURITY.md](SECURITY.md) explains.

## License

[AGPL-3.0-or-later](LICENSE). Contributions need a DCO sign-off, see [CONTRIBUTING.md](CONTRIBUTING.md). Third-party licenses: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
