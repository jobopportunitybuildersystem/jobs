# Milestone 1: first working build

Status: built and checked in the Linux build workspace. Waiting for Tiago's tests (Linux now, Windows later).

## What's in it

* **Setup wizard, all 9 steps.** Language (English / Português de Portugal), login (from milestone 0), how hands-on
  (Max privacy / Balanced / Hands-off + Customise), AI, email, web search, notifications, profile and goals,
  job sources. Steps for later versions say "coming soon" and can be skipped. Progress is saved after login.
* **Pixel dashboard** with real data: overview with the booting computer, progress chart (one block per item,
  good news above the line, rejections below, weeks or months, legend toggles, table view), Needs you
  (next steps due, no reply for N days), Your call (new jobs to keep or skip), this week's goals, Coming up.
* **Add a job:** paste a link and/or the ad's text. "Read the page" (only when turned on) fills in title,
  company, location, salary and deadline from the page's standard job data; it respects robots.txt and only
  opens public internet addresses.
* **Pipeline** (Saved, Applied, Replied, Interview, Offer, Closed) and a **job page** with stage buttons,
  editable history dates (they drive the chart) and next step.
* **Profile:** manual, or imported from a LinkedIn export (.zip, also adds the jobs you applied to on LinkedIn)
  or a Europass CV (.xml or the Europass .pdf). "Import from a CV" says coming soon (needs the AI).
* **CSV import** of applications (English and Portuguese column names, duplicates skipped).
* **Settings:** language, start-up animation (every open / once a day / only the first time / off, plus
  "Show it now"), "no reply" days, preset, export, run setup again.
* **Export:** one .zip in your Downloads folder (JSON + CSV + README). Not encrypted: the app says so.
* **Test builds stop after 30 days:** then only "Export my data" works. Nothing is deleted.
* **App icon:** the small pixel computer.

## Verified so far (in the build workspace)

* 69 automated tests pass (data, stages, chart counts per week/month, goals, Needs you, Coming up, settings,
  profile, page reading with simulated websites incl. robots.txt and private addresses, CSV, LinkedIn,
  Europass XML and PDF, export, expiry, database upgrade from milestone 0, every text in both languages).
* The real app was clicked through in headless Chrome: setup wizard, add job, stages, CSV import, chart,
  profile, settings, lock/unlock, Portuguese. No JavaScript errors.

## Known limits (honest list)

* **Links can't be opened from the app yet:** the job page has "Copy link". Opening in your browser comes later.
* **LinkedIn and Europass importers follow the published file layouts but have never seen a real export.**
  Test Europass with a fake CV made in the Europass editor first.
* **Imported applications only put their "date applied" in the chart.** Other dates aren't in a CSV.
* **The body pixel font's "5" looks a lot like "S"** (e.g. "November 2S"). Readable, but not great for dates
  and money. Easy to swap the body font if it bothers testers.
* The core's error messages are English; the common ones are translated in the app, rare ones may show in English.
* The start-up animation was only seen in Chrome. The Linux and Windows app windows should play it the same
  way; check that.
* The 30-day stop reads the computer's clock: setting the clock back gets around it.
* Ask-the-AI box: hidden until milestone 2. Ready to send: hidden until milestone 3.

## Test checklist for Tiago

Use **fake data only** (fake name, fake jobs). Remove the old test build first; this one keeps its data in
`~/.local/share/jobopportunitybuildersystem-jobs`.

1. **Setup:** pick Português, set a password + recovery key, choose **Mais automático** (this turns page reading
   on), skip the "em breve" steps, fill a fake profile, keep the default goals, finish. Try **Voltar** on the way.
2. **Home:** the computer boots once ("STATUS: OK", ">RUN JOBS", J.O.B.S., progress bar). Everything is 0.
3. **Add a job (link):** paste the link of any real job ad, **Ler a página**. Check what it filled in (or the
   message explaining why not). Save to Decide later / candidaturas.
4. **Add a job (text):** paste only the text of an ad, fill title and company by hand, **Já me candidatei**.
5. **Job page:** Responderam → Entrevista (pick a date in the past), change a date in Histórico, remove a step,
   set a next step for today, then close one job as Rejeitada.
6. **Home again:** blocks in the chart, legend buttons hide/show, Semanas/Meses, Ver como tabela; Precisa de si
   shows the next step; +1 on a goal; Editar objetivos; Adicionar data (e.g. a fake exam).
7. **CSV import** (Definições > Importar candidaturas): paste this and import:

   ```
   Empresa;Função;Estado;Data da candidatura
   Beta Lda;Técnico de Suporte;Rejeitado;02/11/2026
   Gama SA;Analista SOC;Entrevista;10/11/2026
   Delta;Helpdesk;Enviada;20/11/2026
   ```
   Import it a second time: everything should be skipped.
8. **Settings:** switch language, try the animation options and **Mostrar agora**, **Exportar os meus dados**
   (open the .zip from Transferências), **Repetir configuração**.
9. **Lock and unlock.**
10. Optional: a fake Europass CV (.pdf from the Europass editor) in Perfil.

Report anything odd, with a screenshot if you can.
