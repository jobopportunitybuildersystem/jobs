# Security policy

J.O.B.S. keeps a job seeker's CV, emails, applications and AI keys on their own computer,
encrypted. A flaw here can expose very personal data, so security reports come first.

## Reporting a vulnerability

**Please don't open a public issue, discussion or pull request for a security problem.**

Report it privately through GitHub:
[Security → Report a vulnerability](https://github.com/jobopportunitybuildersystem/jobs/security/advisories/new).
Only the maintainers can see it.

Please include:

* what an attacker can do, and what they need first (local access, a malicious job ad, email or file, a website, an AI answer…);
* the steps or a small proof of concept;
* the app version (Settings → About) and your system (Windows or Linux, which version).

Don't include real personal data (yours or anyone else's): use made-up CVs, emails and keys.

## What to expect

This is a small volunteer project, so these are aims, not promises:

* a first answer within 7 days;
* an assessment and a plan within 30 days;
* a fix in a new release as soon as it's ready, with the advisory published after it, crediting you if you want.

There is no bug bounty.

## Supported versions

Only the latest release gets security fixes. Please update before reporting.

## In scope

* The encrypted database and the vault: the password, security key and recovery key logins, the authenticator codes.
* The app's local server: anything another program or a website could reach or change without the launch token.
* Data leaving the computer when it shouldn't: to an AI, a job site, a search service, or in an export or diagnostics file.
* Files the app reads (CVs, job ads, CSV, emails): anything that runs code, reads other files, or crashes the app.
* Stored keys and passwords (AI keys, the mailbox's app password).
* The installers and updates.

## Out of scope

* Someone who already controls the unlocked computer while the app is open.
* What an AI service does with text the user chose to send it (the app shows what is sent and asks first).
* Problems in another program (an AI engine, a browser, the mail server) that the app can't fix: please report those to their makers.
