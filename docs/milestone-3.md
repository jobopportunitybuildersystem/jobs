# Milestone 3: email, finding jobs, goals and reviews, research and people

Tiago asked (27 Nov 2026) for the rest of the CV part (cover letters and the answer bank: see milestone-2.md),
then email, finding jobs, goals and reviews, and research and people, built one part at a time.

## Built: email (27 Nov 2026)

Tiago's choices: no reply → remind at 7 days, suggest closing at 21; recognise replies by code rules first, the
AI only for unclear ones; Outlook/Hotmail later (needs a Microsoft app registration); he tests with Gmail.

* **Connecting** (setup's Email step, or Settings → Email): Gmail (fixed servers; needs 2-Step Verification
  and an app password — the page links to Google's app-password page) or any IMAP/SMTP mailbox. "Test the
  connection" logs in to both servers and finds the spam and drafts folders. The app password is kept in the
  encrypted database. Outlook/Hotmail don't accept passwords from apps any more: Microsoft sign-in is for later.
* **Reading**: IMAP with BODY.PEEK and folders opened read-only, so nothing is marked as read, moved or deleted.
  The first check reads the last 60 days; after that only new messages (UID and UIDVALIDITY per folder). On the
  dashboard it checks when opened if the last check is over 15 minutes old, and with "Check mail".
  What it reads follows the privacy preset line "mailbox": one folder (named by the user); job mail (inbox and
  spam, a message's text opened only when its sender or subject points at a saved job); whole inbox (default:
  inbox and spam, every message checked). **Only job-related messages are stored**; the rest is never kept.
* **Recognising** (code): the job by the contact's address, the sender's domain against the company name (not
  for job sites like LinkedIn), or the company in the subject or text; two jobs at the same company → the user
  picks. The kind by fixed words in EN and PT, in order: offer, rejection, interview, asks for something,
  application received. A matched message with no rule → "A reply?": the user picks, or "Ask the AI" (one email,
  with consent; the AI must copy the sentence that says so, and code checks it's in the email).
* **On a reply** (preset line "replies"): auto update moves the job forward only (info → replied, interview,
  offer; rejection → closed) on the email's date, shown on the dashboard with **Undo** (puts the stage back and
  removes the event); log only shows "Move … to …" to click. Messages with no job: link them to a job.
* **No reply**: after 7 days (Settings) the dashboard card offers "Write a follow-up" (EN/PT, to the contact's
  address or the last sender); after 21 days it also offers closing as "no reply". The follow-up follows the
  preset line "sending": copy; save as a draft in the mailbox's Drafts; or send now (the user reads it first,
  the click is the approval). After a follow-up, the next step "wait for an answer" is set a week ahead.
* **A job's page** lists its emails; "Read" opens the stored text (quoted earlier messages removed).
* Not built yet: Outlook sign-in; reading attachments; calendar invites from emails (part 6).

## Built: finding jobs (27 Nov 2026)

Tiago's choices: all four kinds of source; checked while the app is open, how often the user picks (twice a day
recommended); new jobs to Your call with the fit verdict and dealbreakers; duplicates merged. He asked "can't you
just use Google?": no — Google's Custom Search JSON API is closed to new customers since 20 Jan 2026 and ends on
1 Jan 2027, and reading google.com directly returns nothing; Brave's API now needs a credit card (checked 27 Nov
2026). So web search offers Tavily (free plan, about 1,000 searches a month, no card) or the user's own SearXNG.

* **Sources page** (menu "Sources"; setup's "Web search" and "Sources" steps now real): careers pages, RSS/Atom
  feeds, web searches; each can be switched off, checked alone or removed, and shows when it was checked, how
  many jobs it saw and how many were new, or its error.
* **Careers pages**: Greenhouse (job-boards/boards.greenhouse.io → boards-api.greenhouse.io/v1/boards/{token}/jobs)
  and Lever (jobs.lever.co → api.lever.co/v0/postings/{site}?mode=json; EU too) through their public job lists, no
  key. Any other page only if robots.txt allows: schema.org JobPosting data in the page, else its links that look
  like single job openings.
* **Feeds**: RSS and Atom (refused if they declare XML entities).
* **Web search**: one search per source per check, last week's results, only results that look like job ads.
  Suggested searches are made from the profile's target jobs and region.
* **Job-site alert emails** (on by default, needs the mailbox): during the mail check, emails from LinkedIn,
  Indeed, Net-Empregos and ITJobs that aren't replies have their job links read (fixed link patterns per site);
  matching jobs become leads ("alert:linkedin"); the alert email isn't stored. Application-status emails from those
  sites still go through the reply rules.
* **Only matching jobs**: a job is added when its title matches a target job (all its main words, or all but one
  for long titles; common EN/PT job words count as the same, e.g. analista/analyst, técnico/technician), unless the
  source says "all jobs"; at most 30 new per source per check.
* **Duplicates**: the same link (tracking parts removed) or the same company and title is never added twice;
  links already seen (including skipped jobs) are remembered.
* **Checking**: when the dashboard opens and the sources are due (6 h / 12 h / 24 h / manual), in the background;
  "Check now" on the Sources page. Nothing runs when the app is closed.
* **Your call** cards now show where a job came from, and its fit verdict once its ad is read.
* Not built: AI source discovery (the AI proposing companies to follow); per-site patterns beyond the four alert
  senders; JavaScript-only careers pages (they show no jobs to a simple reader).

## Built: goals and reviews — limits, time, notifications, weekly review (27 Nov 2026)

Tiago's choices: count time in the app, with a daily limit and rest days; notifications inside the app always,
desktop pop-ups and a weekly email digest each switchable by the user; my defaults: review on Sunday (changeable).

* **Time in the app**: one minute is counted while the window is visible and was touched in the last 2 minutes
  (ticks closer than 50 s are ignored; refused while locked). Kept per day, 400 days.
* **Limit and rest days** (setup's Notifications step, Settings → Notifications and limits): daily limit (off, 1 h
  to 4 h; 2 h by default) and rest days. The dashboard shows a gentle reminder once a day when over the limit or
  on a rest day. Never blocks anything.
* **Notifications**: inside the app always; desktop pop-ups (the browser Notification API, asked when the user
  turns them on; on Linux the shell now answers WebKitGTK's notification request, which it otherwise denies) for
  mail checks with replies and source checks with new jobs, while the app is open; weekly email digest to the
  user's own address through the connected mailbox, once a week on the review day.
* **Weekly review** (#/review, "This week" on the dashboard; highlighted on the review day): the week's
  applications, replies, interviews, offers and rejections, new jobs found, time in the app and days over the
  limit, goals, what's coming this week and next, and notes by fixed rules (no applications; 10+ applications in
  4 weeks with no replies → check the CV and targets; interviews → practise; 3+ days over the limit → rest;
  goals met / left). Previous and next weeks.

## Built: research and people — contacts, calendar files, company research (27 Nov 2026)

Tiago's choices: calendar as .ics files; company research from the ad, the company's own site and a web search,
summarised by the AI only from those pages with the source of each fact; my default: contacts kept with each job.

* **People** (job page → Research and people): name, role, email, phone, profile link, notes, last contact.
  Kept with the job (database migration 5, table `contacts`); deleting the job deletes them, and its saved fit
  check, letter and research too.
* **Calendar files**: "Add to calendar" on the job page (filled from the next step and its date) and 📅 on each
  Coming up item. Saves an `.ics` file in Downloads; opening it adds the event to any calendar app (no account,
  nothing sent). Timed events use local time with a reminder 1 hour before; without a start time, an all-day
  event with a reminder the evening before. Lines folded at 75 bytes without splitting a letter.
* **Company research, code**: reads the saved job ad, the company's website (guessed from the job link unless it
  is a job site; editable), its about page (first same-site link that looks like about/sobre/quem somos/empresa),
  and up to 6 web search results for the company's name (Tavily or SearXNG, when set up). robots.txt is
  respected; a page that can't be read is shown as a note and the rest goes on. Works without an AI: the pages
  read are listed with their links.
* **Company research, AI** (optional, "Write the facts with AI"): up to 10 facts, each with a topic, the page it
  came from and the exact words. The core keeps a fact only if those words are in that page and the fact adds
  no number or name the page doesn't have; the rest are counted as thrown away. Nothing personal is sent (only
  the company's name and the pages), so no personal-data question is asked; the usual "what will be sent"
  preview still appears for online AIs.
* Not built: contacts used by Ask AI or follow-ups; a list of all people across jobs; reading JavaScript-only
  company sites.

## Tutorial and real-AI test (27 Nov 2026)

* **Tutorial** brought up to date: new steps for the weekly review, a job's page (fit check, cover letter,
  people, company research, calendar) and Sources; the replies from email, the calendar button, the CV builder,
  the practice interview and the new Settings are in the existing steps' texts. People who saw it before see the
  new one only from Settings → tutorial again.
* **Real-AI test** (`core/tests/real_ai.py`, workflow "Real AI test", started by hand): downloads the app's own
  local engine and a model (2B by default: the weakest the app offers) on GitHub's machines and runs every AI
  feature through the app's API on made-up data: self-test, read CV, read ad, fit check, CV rewrites, CV builder
  prompt (run even though the app offers it only to strong AIs), Ask, STAR, practice-interview coach, cover
  letter (EN and PT), two emails (EN interview, PT rejection) and company research (with a page about another
  company with a similar name). The report has every AI answer word for word, what the app's checks kept or threw
  away, times, and right/wrong where the made-up data has a right answer. `--dry` checks the script without an AI.
* **Relay test** (`--relay DIR`, 28 Nov 2026): the app's online-AI connection, with each request answered
  through files in DIR. With answers that follow the instructions, every feature passed; it found
  checks that threw away good answers (a Portuguese email: "Candidato-me" after the greeting line) and app
  bugs: "compTIA Security+" in letters, Ask's job record calling all the ad's skills "skills to brush up"
  (which led the 2B model to say Linux was missing), and prompt examples that were the test CV's own lines.
  The fit check found "OT/ICS" met from the PLC work: that is the AI's judgement, so no rule was added.
  Cover letters now ask the AI to translate CV facts into the letter's language; without an AI, a warning
  says when parts are in another language.
