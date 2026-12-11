# Milestone 2, part 1: the AI engine

Status: built and checked in the build workspace. Waiting for Tiago's tests (Linux).
Part 2 (reading a CV into the profile, the CV review and builder, Ask the AI, fit check, dealbreakers in setup): built, see below.

## What's in it

* **AI setup** (Settings → AI setup, and step 4 of the setup wizard). Four big choices — *On this computer*,
  *Continue with ChatGPT*, *OpenRouter*, *No AI* — and under "More options": OpenAI, Anthropic, Google Gemini,
  Mistral, Groq (own API key), Ollama, LM Studio, and any OpenAI-style service. Every option shows its pros and
  cons in plain words, including what is sent where and who pays.
* **AI on this computer, one click.** The app suggests a model from the computer's memory (16 GB → Qwen3.5 4B;
  less → Qwen3.5 2B with a warning; 9B is offered but never the default), shows the exact download sizes
  (engine + model) before anything starts, downloads with a progress bar (resumes after a break), checks every
  file against its pinned SHA-256, and runs llama.cpp's server only on 127.0.0.1 with a random key, offline,
  started when needed and stopped when the app locks. Processor only, or the graphics card through Vulkan.
* **Continue with ChatGPT**: OpenAI's official "Sign in with ChatGPT" for open-source and local apps (OAuth with
  PKCE, ID token checked, tokens only in the encrypted database, sign-out cancels them). Uses the user's
  ChatGPT plan; no API key.
* **Keys** are stored only in the encrypted database and never shown again. Models can be listed from the
  service (OpenRouter's list shows prices).
* **Usage**: requests, tokens and cost (where the service reports it: OpenRouter) this month, per service and
  model. (Monthly limits were removed on 25 Nov 2026; paid models show a warning instead.)
* **Free options, marked**: in OpenRouter's model list free models are tagged "free" and can be shown alone;
  the setup texts give each free plan's real limits and data terms (OpenRouter free, Groq free, Mistral free
  mode, Google's free quota).
* **"Too many requests"**: when a service asks to wait (free plans allow few requests per minute), the app
  waits as asked, up to 2 minutes, with a countdown on screen; a longer wait or a used-up daily limit stops it
  with a clear message.
* **Personal data rule (for part 2)**: the first time a task would send personal data (CV, profile) to a
  service that may keep or train on it (Mistral free, Google's free quota, OpenRouter free models, unknown
  services), the app warns and asks; the user then decides (this time / don't ask again / cancel), and can
  change it in AI setup.
* **Privacy**: before a job ad goes to an online AI, the app shows exactly the text that will be sent and asks:
  cancel / send this time / send and don't ask again (changeable in AI setup). Local options never ask.
* **AI self-test**: the real job-ad task on four made-up ads (English, Portuguese, a scam, a junior role asking
  for years), checked by code. Verdict: good / usable / not reliable; any invented fact = not reliable.
* **Reading a job ad** (Add a job → "Read the ad with AI", and on each job's page):
  * three small requests (facts, requirements, the rest), same instructions, ad first — easy for small models;
  * every item must quote the ad; code removes anything whose quote isn't in the ad, numbers that aren't in
    their quote, "remote/hybrid/on-site" without words that say so — and lists what it removed and why;
  * code decides required vs a plus (keywords in the line or its section title), what's not stated, the
    questions to ask, warning signs it can see itself (pay to apply, WhatsApp/Telegram only, bank details,
    crypto, junior role asking for 3+ years, very long duty lists), and nights/weekends/shifts lines;
  * fills the empty form fields; for fields you already filled in it offers the AI's value with a "Use" button;
  * notes are translated into the app's language, quotes stay in the ad's language;
  * the notes, the interview preparation (examples to prepare, skills to brush up, company facts, questions)
    and a copy of the ad are kept with the job.
  * With *No AI*, the button checks the ad for warning signs and shifts by code alone.
* **Progress and time left** (after the first smoke test, 25 Nov 2026): every AI task shows a moving pixel bar
  whose next block blinks, the time so far (ticking every second) and "about X left". The app measures how long
  each step takes with each AI (per model, and processor vs graphics card) and keeps an average of recent runs;
  the self-test teaches it too. The very first run with a new AI shows only the time so far. Longer ads get a
  longer estimate. Past the estimate it says "taking longer than usual, but still working". Seconds spent waiting
  for a busy online service don't count as the AI being slow.
* **Local AI threads**: the app no longer sets a thread count; llama.cpp uses the real processor cores itself
  (Linux and Windows) and leaves out Intel's efficiency cores. The old guess (half of `os.cpu_count()`) made the
  2-thread GitHub machine use only 1 thread.
* **Smoke-test misses fixed**: "A Minhotec" → "Minhotec" (a leading Portuguese article is dropped from company
  names, by code; names that really start with one, like "O Boticário", lose it too); "Work From Home" is now
  explicitly "remote" in the instructions (the honesty check already accepted it: the model had left it empty).
* Fix: the pixel font drew "fi" as one letter that looked like "A" ("Aelds"); ligatures are now off everywhere.

## Tutorial and Start over (25 Nov 2026)

* **Tutorial**: right after the one-time welcome, a 13-step tour points at the real parts of the dashboard
  and the menu (Back / Next / Skip, Esc skips). Settings → "Show the tutorial again".
* **Start over** (unlock screen → "Forgot your login? Start over"): explains that encrypted data can't be
  opened without the login, suggests the recovery key first if there is one, and needs the word START OVER
  typed. Nothing is deleted: vault.json and jobs.db* move, still encrypted, to old-data/<date-time>; prefs
  and AI downloads stay; setup starts again. Refused while unlocked.

## "Easy to read" lettering (25 Nov 2026)

* Choice "Lettering: Pixel (retro) / Easy to read" on the first setup screen (its hint and the "Easy to
  read" option are always shown in that lettering) and in Settings. Saved in prefs.json, so it works
  before login too.
* Easy to read = Atkinson Hyperlegible Next (Braille Institute, for low vision; SIL OFL 1.1) for all text;
  headings, small labels, big numbers and chart labels are resized. The pixel computer stays.

## Part 3 (planned, Tiago, 25 Nov 2026): CV review and CV builder

Comes right after part 2 (which reads the CV into the profile), before the browser extension.

* **Brutally honest review**, two kinds: a general one against the jobs in the profile, and a tailored one
  for any saved job ad. Built as a framework so weaker AIs give consistent results: code does the checks it
  can (dates, gaps, length, missing contact details, keywords from the target ads), the AI does small,
  checked steps from a playbook; nothing invented (the CV/letter honesty rule applies).
* **3 templates** recommended with guidelines (which one suits the user and why); the user picks.
* **Fields**: an interactive list of sections and fields to include; the AI pre-selects with a reason for
  each, and the user can change every choice by hand.
* **Files**: PDF and Word (.docx).
* **"Write my CV from a prompt"**: free text to the AI, only for capable models (self-test "good" and an
  online or big model); others get the guided way only.
* **In setup** (Tiago, 27 Nov 2026): a "Your CV" step after "Profile and goals": "I have a CV" (the AI reads
  it into the profile, reviews it, offers an improved version) or "I don't have one" (build one from the
  profile). Skippable, with a reminder later.

### Built: step 1 of 4 (27 Nov 2026) — reading a CV, and setup's "Your CV" step

* **Reading a CV** (PDF or .docx; setup's "Your CV" step and Profile → "Read my CV"): code takes the text,
  email, phone, links, dates, gaps (6+ months) and results with numbers; the AI does 3 small steps
  (basics; jobs; education and skills) and every value must be found in the CV, or it's left out and
  listed. The summary paragraph is copied from the CV by code. At most 5 suggested skills, each with its
  sentence, never certifications, years or seniority; unused unless ticked; unticked ones are never
  suggested again. The CV is personal data: services that may keep it get the warning and their own
  consent. Without AI: contacts and links only. The CV text and last reading are kept (encrypted) for
  the review.
* **Choosing**: one window, field by field: empty fields ticked; different values "keep yours / use the
  CV's" (keeps yours by default); lists add only new items; history replaces only if ticked; interview
  notes (results with numbers, gaps) and what was left out are shown.
* **Setup "Your CV"** (after Profile and goals): the 4 preference questions (saved as cv_prefs), "I have a
  CV" / "I don't have one" (points to the builder on the CV page). Skippable; "Needs you" shows "Add your CV" until one is read.
* Next: step 2 (the review), step 3 (the builder), step 4 (Ask the AI, fit check, dealbreakers).

### Built: step 2 of 4 (27 Nov 2026) — the honest CV review

* New "CV" page (menu, tutorial stop): the CV file, the CV preferences, the review, and the builder (step 3).
* Review by code (cv_review.py), so every AI or none gives the same answer: length (pages from the file,
  or words; limit from the user's choice or 1 page under 5 years), walls of text, a target job named in
  the top third, typos (pyspellchecker's Portuguese and English word lists; near-certain typos only;
  "It's spelled right" silences a word), impossible and mixed dates, gaps of 6+ months (the user can
  explain them in one line), results vs duties, contact details, personal details against the user's
  choices (photo guessed from a picture in the file), CV language. Against a saved job: the ad's
  must-haves the CV doesn't seem to mention, with "never add what you don't have".
* Verdict: Ready to send / Needs work / Start over (3+ rejects, or too long and no target), the 3 most
  important fixes first, then the rest, then what passed. Setup shows the verdict and top 3 after reading.
* "Suggest better lines (AI)": one small request per duty line (at most 5); code drops any suggestion
  with a number, a name or a tool not in the original line; numbers are left as [placeholders].
* Read without AI: the review says it's partial (jobs and dates weren't read).

### Built: step 3 of 4 (27 Nov 2026) — the CV builder

* On the CV page, for the jobs in the profile or a saved job. Starts from the profile (and the last CV
  reading for gaps), so it also works with no CV ("I don't have one" in setup points here).
* **3 layouts**: Classic (newest first; steady history), Skills first (skills and key results on top;
  under 2 years of experience, or the wanted jobs differ from the recent ones), Europass-style (labels on
  the left; when applying in other EU countries). Fixed rules pick one and say why; the user changes it.
* **Every item ticked or not by fixed rules, with the reason shown**: page limit (1 or 2) caps jobs, lines
  per job, skills, education, certificates; jobs over 15 years old start unticked; lines with numbers are
  marked "has a number" (the user unticks the ones that aren't results); skills that fit the wanted job go
  first; only explained gaps are offered; personal details follow the CV preferences and are printed only
  when the user types them (no "Driving licence" without a category). Headline (with suggestions),
  summary, contact details editable. Photo upload (PNG/JPEG, 3 MB) only used if ticked.
* **Files**: PDF (ReportLab, Carlito font) and Word (python-docx, Calibri), English, Portuguese or both,
  saved in Downloads with plain names (CV-Name-layout-lang.pdf); the PDF page count is checked against
  the limit. Only ticked items go in; Skills first doesn't repeat key results under the job.
* **"Ask the AI to choose for you"**, capable AIs only (self-test "good", and online or the 9B local
  model): the user writes what CV they want; the AI gets the items as codes (J1, J1.B2, S3, A1) and may
  only choose codes, the layout, a headline (12 words) and a summary (60 words). Code ignores unknown
  codes and throws away a headline or summary with a number or a name that isn't in the CV or profile.
  Limit: a number that is in the CV but used out of context isn't caught, so AI text is tagged "written
  by the AI: check it". Personal data: the usual consent and training warning.

### Built: step 4 of 4 (27 Nov 2026) — dealbreakers, fit check, Ask the AI

* **Dealbreakers** (new setup step after "Profile and goals", and Profile → Dealbreakers): too far (on-site or
  hybrid and not in the user's places: the app can't measure distance, so the user lists the towns they can
  get to; where they live counts), on-site only, night/weekend shifts, far more experience than theirs (N
  years more, default 3), unreasonable tasks (very long duty list or an AI warning sign with its quote), no
  salary shown, pay below their aim, and their own words ("call center"). Nothing ticked by default. Checked
  by code; unknown facts never hit. A hit shows "Skip?" with the reasons on the Your call card and in the
  fit check; nothing is hidden or skipped for the user.
* **Fit check** (each job's page): by code, the same with any AI or none. Every requirement the ad reading
  found (required, unmarked, a plus) is met / missing / unclear with the reason and the user's own line as
  evidence; requirements made only of everyday words ("good communication") are "unclear: show it with an
  example". Plus experience years asked vs the work history, way of working, place, pay, shifts. Verdict
  (required skills, place and pay weigh most): poor = a dealbreaker, pay below, place or way of working not
  accepted, or most required things missing; good = nothing important missing and at most 2 unclear;
  otherwise maybe. A missing required item gets the honest tip (don't claim it; learn it; say what's
  closest). Saved with the job; Ask the AI uses it.
* **Pay** is compared only when the ad and the profile say the same period (new Profile field "per month /
  year / hour"); never converted (12 or 14 payments a year would be a guess).
* **"Check with AI"**: one request with the requirements code couldn't confirm (at most 12) and the user's
  lines. The AI may only say "met" by quoting one of the user's lines (code checks every word is in one
  line) and may point at the closest related line for the tip. It can't make anything worse.
* **Ask the AI** (home screen, side column): answer style chosen on first use (short / detailed / bullet
  points, changeable). Code picks the records the question needs, each with a code (T today, P profile, E
  work, D education, R results, B explained breaks, G goals, A jobs, J notes for jobs named in the question
  or at the interview stage), within 12,000 characters for local AI and 40,000 online. The AI answers only
  from them and lists the codes, which show as links. "Not in your data" says what's missing; general advice
  is marked. Numbers or names that aren't in the records or the question, or no sources, show a warning.
  Changes (a job's stage or next step) come back as a button; nothing changes until the user clicks. The
  usual "what will be sent" and personal-data consent. Answers stay on screen for the session only.

### Built: interview prep (27 Nov 2026)

* New "Interviews" page (menu, tutorial stop), everything by code from what the app already has:
  * **Jobs to prepare for**: applied / replied / interview / offer jobs with an ad read, interview stage
    first; each with its notes (examples to prepare, skills to brush up, company facts, interview process,
    questions to ask) and its fit verdict.
  * **Stories ("Tell me about a time…")**: 8 common questions (or the user's own), started from a CV line
    or blank; the user's words, then Situation / Task / Action / Result. "Put in order (AI)": one request; the
    AI may only reorder and tidy the user's words; code throws away a part with a number or a name the user
    didn't write (capitals at the start of a sentence and "I" don't count as names); a missing number stays
    [number?]. At most 40 stories, saved encrypted.
  * **Results with numbers**: from the CV reading and the profile's work history, each with "Make it a story".
  * **Gaps and changes to explain**: gaps of 6+ months with the user's one line (the same answers as the CV
    review) and, when the wanted jobs differ from the recent ones, the change of field; with how to say it.
  * **Weak spots**: required things the open jobs ask for that the profile and CV don't show (fit check by
    code), how many jobs ask, and the user's own honest answer, saved.
* Ask the AI also gets the stories (S codes) and prepared answers (W codes).
* The honesty check shared with the CV builder's prompt mode now ignores capitals at the start of a sentence.

### Built: practice interview (27 Nov 2026)

Tiago's choices: questions mixed for a chosen job; code checks plus an AI coach; at most one follow-up.
Answers: spoken + typed was chosen; **typed is built, spoken is waiting** (see below).

* On the Interviews page: pick a job (or none) and 6 or 8 questions. Code picks them in interview order:
  tell me about yourself; why this job (or why now); the change of field or the last gap; experience with a
  required thing the user has (from the fit check); a duty from the ad; a weak spot ("how would you handle
  that?"); "tell me about a time" (one the user has a story for, so it gets practised); a strength; and
  always last "Do you have any questions for us?". EN and PT.
* After each answer, by code: length (40 to 300 words), "I" vs "we", a number in a story answer, filler
  words, a question at the end (closing), and numbers not in the CV, profile or stories ("fine if true;
  never make one up").
* Follow-up: code decides (too short → a concrete example; more "we" than "I" → what YOU did; no number →
  the result), at most one per question; fixed wording, or the AI's wording if code accepts it (ends with
  "?", no new numbers or names). The user can skip it.
* AI coach (one request per answer): one tip of at most 40 words; thrown away if it has a number or a name
  that isn't in the question, the answer or the user's data. Personal data: the usual consent.
* Summary at the end: what failed how often, questions to practise, "Save as a story" for story answers.
  The last 20 practice interviews are kept (encrypted), to see or continue.
* **Spoken answers** (Tiago chose option A: the speech engine on the computer, built by our CI):
  * whisper.cpp v1.9.6 (MIT) is built by the desktop CI job (static, CPU, any x86-64 CPU with AVX2; no
    OpenMP) and packed inside the core as whisper/whisper-cli. A CI step transcribes whisper.cpp's sample
    with the tiny model (proves the program and the app's flags) and prints the speech models' sizes and
    SHA-256 from Hugging Face's API.
  * The speech model is downloaded only if the user chooses it: "small" (better, recommended) or "base"
    (faster), multilingual, q5_1: ggml-small-q5_1.bin 190,085,487 bytes (181 MB) and ggml-base-q5_1.bin
    59,707,625 bytes (57 MB), SHA-256 pinned from the CI log of 27 Nov 2026 and checked after download.
    The first CI run transcribed the JFK sample correctly with the app's flags (-l -t -nt -np).
  * The window records the microphone (Web Audio) and sends a 16 kHz mono 16-bit WAV (no converter
    needed); the core checks the format, runs whisper-cli with the app's language, and returns the text,
    which is added to the answer box for the user to check and edit. Nothing is sent anywhere; the
    recording isn't kept. At most about 4 minutes per answer.
  * Linux: WebKitGTK has no microphone prompt and denies it unless the app answers. The shell now enables
    media streams and allows audio-only requests, only in our own window (camera and the rest stay denied).
    Windows (WebView2) shows its own prompt.

### Built: cover letters and the answer bank (27 Nov 2026)

Tiago's choices: a short letter plus an email version; modern and direct; in the ad's language; when something
required is missing, the user picks per letter "show my closest real experience" (default) or "don't mention
it"; CVs per job are rebuilt when needed (no saved copies).

* **Cover letter** (each job's page): code picks the facts — the job, a duty from the ad that matches the user's
  lines, the 2 results (lines with numbers) closest to what the ad asks, up to 2 required things the user has
  (fit check), the closest real experience for a missing one (only when "Check with AI" found it in the CV), the
  notice period, the contact person — and writes a complete letter from fixed sentences, EN and PT, with no AI.
  "Write with AI": one request rewords each part from those facts only; a part with a number or a name that
  isn't in the facts, or too long, is thrown away and the code's sentence stays (shown). Code flags clichés and
  length (250 words; email 120). Everything editable; the latest letter is kept per job; PDF + Word saved in
  Downloads ("Letter-Name-Company.pdf" / "Carta-…").
* **Answer bank** (Interviews page): 11 common application-form questions (about you, salary, start date, why
  leaving, why this work, moving, travel, driving licence, strength, something to improve, references), answered
  once; salary, start date and "about you" are suggested from the profile until the user saves their own. Ask
  the AI can use them.
* **Not built: the "AI interview" at setup** from the first spec. The profile step (required fields), reading
  the CV, the CV review's questions (gaps, right words) and the answer bank now cover what it was for.

### CV playbook (Tiago, 27 Nov 2026)

* **Each user's preferences first**, asked in a fixed way; each answer becomes a rule the code checks, so
  weak models only follow rules: country norms (Portugal / other EU / UK-Ireland / US: photo, personal data
  and length defaults), maximum pages (1 or 2; default 1 under 5 years of experience), photo and personal
  data (photo, date of birth, nationality, driving licence, city), CV language (Portuguese, English, both).
* **Rejects in the first 10 seconds** (Tiago): too long or cluttered (over the page limit, walls of text);
  no clear target (the top third doesn't say which job); errors and gaps (typos, inconsistent dates,
  unexplained gaps).
* **Fixes, not rejects**: duties instead of results: suggest turning them into results, never inventing
  numbers: the app asks the user for them.
* **Gaps** of 6 months or more: the user is asked to explain them.
* **Spelling**: built-in Portuguese and English dictionaries, checked by code (offline, same result every time).
* **Verdict**: "Ready to send / Needs work / Start over", the 3 fixes that matter most first, then the full
  checklist.
* **Templates**: classic chronological, skills-first (hybrid), Europass-style.

## Changes after Tiago's first Linux test (25 Nov 2026)

* **Graphics card**: his log showed reading at ~70 tokens/s, i.e. the processor, though the NVIDIA driver was
  loaded. Likely cause: the core is packed with PyInstaller, which puts its own library folder first on
  `LD_LIBRARY_PATH`; llama-server inherited it, which can stop the graphics driver from loading. The engine
  now starts with the user's own environment (PyInstaller's saved original, minus any app-bundle or AppImage
  folder). Not proven yet: the next test shows it.
* **"Ran on"**: the self-test report says which chip ran the AI (from llama.cpp's own start-up messages:
  device and how many layers went to it) or which service and model, plus the time per ad. If "Graphics
  card" was chosen but not used, it says so in plain words.
* **Graphics card check** (AI setup → On this computer): downloads the graphics engine (34.5 MB) if needed,
  runs llama.cpp's device list, and recommends Graphics card plus the biggest model that fits the card's free
  memory with 1.2 GB to spare (9B too when it fits), or the processor and the memory-based model. Chips built
  into the processor don't count (llama.cpp's own flag when printed; otherwise by name or memory size).
* **Monthly limits removed** (Tiago's decision): no limit settings, no blocking. Paid models (OpenAI,
  Anthropic, Gemini direct, OpenRouter models without ":free") show a warning in AI setup and on Usage this
  month: it costs money, the app doesn't stop it, set a spending limit on the service's website.
* **"Free online AI"**: a big button like the others, leading to one page with OpenRouter (free models only
  shown), Groq and Mistral, each with its limits and data terms; picking one opens its normal panel with a
  way back.
* **Setup**: an "Exit full screen" button on setup and unlock screens (F11 already worked); the profile step
  needs name, jobs you're looking for, where you live and at least one skill. Fixed a stray "null" under the
  profile form when there was no imported history.
* **App icon**: a bigger pixel computer (46x38) with "J.O.B.S." on the screen; readable at 48 px.
* **Diagnostics file** (test builds: Settings → Your data, and the expired screen): a .zip in Downloads with
  info.json (version, system, AI setup and speeds, self-test results, usage counts, recent AI tasks and
  errors) and engine.log. Built from an explicit list of fields: no profile, CV, ads, companies, mail, keys
  or passwords (a test checks a saved key and a profile name never appear).

## Free online AI page, checked against each service (25 Nov 2026)

* Listed: OpenRouter (free models), Groq, Mistral, Cloudflare Workers AI (new: account ID + API token with
  Workers AI Read; 10,000 "neurons" a day free; by its terms no training and no keeping of content; models
  listed through its model search, which the docs don't describe in detail, so the list is read defensively).
* Left out after checking: Cerebras (now a $5 trial that expires after 30 days, then access stops), GitHub
  Models (retired on 30 July 2026), Google's free tier (its terms allow only paid use for apps used in the EU).
* A task now checks the setup (key, model, account) before asking to send anything.

## Verified in the build workspace

* 104 automated tests pass, with fake AI services: the honesty guard, required/plus keywords, numbers and
  dates, the three-step task, services that refuse structured output, garbage answers retried once, errors,
  model lists, prices and free models, waiting after "too many requests" (as asked, too long, daily limit),
  limits on by default, the personal-data rule, Anthropic and ChatGPT request formats, the ChatGPT stream and plan-limit error,
  the self-test (a careful fake model scores 100 %, an inventing one is "not reliable"), downloads (resume,
  wrong checksum deleted, unsafe archives refused, the whole install job), the ChatGPT sign-in checks
  (state, nonce, signature with a test key, missing plan permission), consent, limits, usage, saving the read
  with the job, configuration checks.
* The real llama.cpp b12359 Linux file was downloaded here: its SHA-256 matches the pin. It was started with the
  app's exact command: every option accepted, requests without the key refused (401), the JSON shapes accepted
  and enforced while writing, and the whole three-step task ran against it through the app's own start-up code.
  (With a tiny random test model, so this checks the plumbing, not the quality of answers.)
* The screens were walked in English and Portuguese with a fake AI: setup, self-test, reading an ad while adding
  a job (with a forced "wait 4 s" to see the countdown), the notes on the job page, the limits window, the
  consent window.

## Not verified yet — needs you or CI

* **Real model answers and speed.** Hugging Face can't be reached from the build workspace. Run
  *Actions → AI smoke test → Run workflow* (pick a model): it checks every pinned file against GitHub and
  Hugging Face, downloads the engine and the model with the app's code, runs the self-test and reports the
  verdict, seconds per ad, the machine, the threads llama.cpp used, and where the time went (reading vs
  writing, and how much of the ad was reused between the three steps).
  * First run (25 Nov 2026, qwen3.5-4b): **good**, 36/38 checks, no critical failures; 287 s per ad. That runner
    is GitHub's free machine for private repos: 2 threads and 8 GB (not 4 cores and 16 GB, which is for public
    repos), and the app used only 1 thread. Not representative of a moderate computer: Tiago's own test decides.
* **The model downloads themselves** (only their published sizes and SHA-256 were read; the smoke test checks
  them properly).
* **Continue with ChatGPT**: written from OpenAI's documentation (preview); needs an account with a plan that
  allows it. If it fails, the app shows OpenAI's error.
* OpenRouter and the other key-based services with real keys; Vulkan (graphics card); Windows.

## How to test (Linux)

1. Install the new build. Settings → *Open AI setup*.
2. *On this computer*: press *Check for a graphics card* first, then check the suggested setting, model and
   sizes, download, then *Run the self-test*. The report says what it ran on: with Graphics card it should name
   the RTX 2060 and "the whole model".
   (5–15 minutes the first time). Do it once with *Processor only* and once with *Graphics card*, and note the
   times. Watch the progress bar: it should move, the time should tick, and from the second run it shows the
   time left. Try *Read the ad with AI* on two or three real ads (paste the text).
3. If you have an OpenRouter key: pick OpenRouter, save the key, *Load the models*, tick *Show only free
   models* (or pick a paid one), confirm the limits when asked, read an ad (you'll see what is sent first),
   check *Usage this month*. A Groq free key is a good second test: it will make the app wait at times.
4. If you have ChatGPT Plus or Pro: *Continue with ChatGPT*, sign in in the browser, pick a model, read an ad.
5. Open a saved job: the notes, the interview preparation and the original ad should be there.
