# HireLoop AI recruiter agent

**An AI recruiter that sources, scores and contacts candidates on LinkedIn every working day, with one human approval per role.**

[**▶ Live demo**](https://hireloop-agent.streamlit.app)
[Solution design (PDF)](docs/Solution_Design.pdf) ·
[Prompts and templates (PDF)](docs/Prompts_and_Templates.pdf) ·
[Sample output](docs/sample_output.md) ·
[No-code version (n8n)](n8n/README.md)

![HireLoop dashboard home](docs/screenshots/1_home.png)

A team member gives the agent a role: the job description, must-haves, nice-to-haves, exclusions, a target
number and an application method. From then on it runs the outreach loop on LinkedIn every working day:
intake, one-time template approval, search, score and rank, connection request, job message, follow-up,
reply handling and tracking. The only human step is approving the three message templates once per role.

It runs fully offline against a mock LinkedIn of 32 fictional profiles, so the whole flow can be shown
without touching real people. When you're ready, it can switch to a real test account, either for free through the open-source `linkedin-api` library or through
Unipile's paid API.

## Live demo

**[Open the dashboard](https://hireloop-agent.streamlit.app)**
(hosted on Streamlit Community Cloud, from the `redesign-dashboard` branch). It shows the result of the offline
demo: three roles for two clients, 12 working days on a fake clock for the first client and 10 for the second, all with fictional people. If the page
says the app is asleep, press the wake-up button and give it about 30 seconds. A GitHub Action visits it every
6 hours to keep it awake.

To run the same demo on your own machine, see [Run the demo](#run-the-demo-offline-about-1-minute).

## Scoring evaluation on real CVs

`scripts/evaluate_scoring.py` measures how often the agent's scoring agrees with a person on real, anonymised
CVs from a public dataset. You label 30 CVs yourself, the agent scores the same 30, and the script reports the
agreement, precision, recall and rank correlation. Steps are in [eval/README.md](eval/README.md).

**First result** (30 CVs from the [Kaggle resume dataset](https://www.kaggle.com/datasets/snehaanbhawal/resume-dataset),
labelled by hand, role "Senior Accountant", scorer Gemini 3.5 Flash-Lite):

| Metric | Result |
|---|---|
| Recall on strong candidates (my "good" CVs the agent also rated good) | **100%** (6 of 6) |
| Precision on "good" (agent's "good" picks I also rated good) | 33% (6 of 18) |
| Same contact decision (contact vs don't) | 60% |
| Same label (good / maybe / no) | 50% |
| Rank correlation (Spearman) | 0.61 |

| My label \ Agent | no | maybe | good |
|---|---|---|---|
| no | 9 | 1 | 4 |
| maybe | 2 | 0 | 8 |
| good | 0 | 0 | 6 |

The agent never missed a strong candidate and ranks CVs in broadly the same order as a person, which is what a
first-pass screen needs. It is too generous with borderline profiles: most of its extra "good" picks were CVs I
rated "maybe". Tightening that is the next tuning target. The CV text and labels are not in the repository.

## How it works

```
 Role form ─► 1 Intake ─► 2 Templates ─► team approves once
                                                │
          ┌─────────────── every working hour ──┘
          ▼
   3 Search (talent pool first, then LinkedIn)
          ▼
   4 Score and rank   AI says yes / no / unknown per criterion, code computes 0-100
          ▼
   5 Connection note ─► 6 Job message ─► 7 One follow-up
                                │
                                ▼
                         8 Replies: answer from the JD, flag a human, or stop
                                ▼
                         9 Tracking: dashboard, CSV, Google Sheet

 Safety guard on every LinkedIn action: daily and weekly caps, pacing, working hours,
 warm-up, adaptive slow-down, kill switch
```

**Scoring:** must-haves are worth 60 points (unknown counts half), nice-to-haves 30, a target company or
industry 10, and any failed must-have caps the score at 40. Only people at 60 or more are contacted, best first.

**Messages:** the AI writes only one personal line (`{hook}`, for example "your move from EY to PepsiCo Egypt").
Every other word comes from the approved template and the job description. Before sending, code checks the
200-character limit, the confidential client name, numbers that aren't in the JD or profile, and links.

## The dashboard

The team's view of the agent, in [`dashboard.py`](dashboard.py) (Streamlit). Screenshots are from the offline demo.

### Home
The screenshot at the top of this page. What needs a person right now (here, a salary question the agent can't answer), the headline numbers
(contacted, replied, applied, invites accepted) and one card per open role.

### Dashboard
![Dashboard](docs/screenshots/2_dashboard.png)
The four numbers the brief asked for (invites sent, acceptance rate, reply rate, applications) plus
shortlisted people and how many came from the talent pool. Charts break them down by role, and show where
candidates are now and how match scores spread. Filter by role at the top.

### Candidates
![Candidates](docs/screenshots/3_candidates.png)
Everyone the agent shortlisted, with match score, status and role. Search by name, company or skill, filter by
status or period, and open a person to see why they matched and their full timeline (shortlisted, invited,
connected, job sent, followed up, replied, applied).

### Conversations
![Conversations](docs/screenshots/4_conversations.png)
Every LinkedIn chat the agent had, like a messaging app. Each message the agent sent has a **receipt** that
shows where every part came from (role file, JD, profile or AI) and which checks it passed.

### Roles
![Roles](docs/screenshots/5_roles.png)
Each role's progress against its target, its status (Open, On hold, Filled) and its three message templates,
with the placeholders highlighted. This is where the team approves or edits the templates.

### Talent pool
![Talent pool](docs/screenshots/6_talent_pool.png)
Everyone HireLoop has screened, kept for 365 days and re-scored for each new role before LinkedIn is searched.
In the demo, 13 people for the second client's role came straight from the pool, with no search and no invite.

## Tech stack

| Part | Technology |
|---|---|
| Language and tooling | Python 3.12, uv, pytest (97 tests) |
| AI | Google Gemini (`gemini-3.8-flash`, google-genai SDK), JSON output checked with Pydantic, rule fallback for every step |
| LinkedIn | One adapter interface: mock (demo), Unipile REST API and webhooks (httpx), or the free `linkedin-api` library |
| Data | SQLite, CSV export, Google Sheets (gspread), pypdf for JD files |
| Scheduling | APScheduler, Cairo working hours (zoneinfo), a fake clock for the demo |
| Dashboard | Streamlit, pandas, Altair, fpdf2 |
| Hosting | Streamlit Community Cloud, GitHub Actions keep-awake job, Dev Container |
| No-code | n8n workflows with Data Tables |

## Documents

| Document | What it covers |
|---|---|
| [docs/solution_design.md](docs/solution_design.md) | Architecture, tools and models, each workflow step, LinkedIn safety, assumptions |
| [docs/prompts_and_templates.md](docs/prompts_and_templates.md) | Every system prompt, the scoring logic, and the 3 templates for each of the 3 methods (EN and AR) |
| [docs/sample_output.md](docs/sample_output.md) | A ranked list of 23 candidates for the test role, with score and reason |
| [docs/cost_estimate.md](docs/cost_estimate.md) | AI and tool cost per role for 50 candidates |
| [docs/demo_script.md](docs/demo_script.md) | The live demo, step by step |
| [docs/assumptions.md](docs/assumptions.md) | The 8 assumptions behind the design |

## Setup

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/MariamAsall/HireLoop-Agent.git
cd HireLoop-Agent
uv sync
cp .env.example .env        # then paste your Gemini key into .env (optional)
uv run pytest -q            # all tests should pass
```

**AI.** The agent uses Google Gemini on the free tier. Get a key at https://aistudio.google.com/apikey and put
it in `.env` as `GEMINI_API_KEY`. With no key, or with `--offline`, every AI step falls back to plain rules
and the agent still works. A failed or slow AI call never stops the loop.

## Run the demo (offline, about 1 minute)

```bash
uv run python -m app.cli reset
uv run python -m app.cli --offline simulate --fresh --days 12     # two roles for one client, 12 days on a fake clock
uv run python -m app.cli status
uv run python -m app.cli receipt nile-senior-accountant "Mariam Fathy"
uv run streamlit run dashboard.py                                 # the team dashboard
```

To show the talent pool, open a role for a second client four weeks later:

```bash
uv run python -m app.cli --offline intake roles/pharos_senior_accountant.yaml
uv run python -m app.cli --offline approve pharos-senior-accountant --yes --by Mariam
uv run python -m app.cli --offline simulate --days 10 --start 2027-01-17T09:00
uv run python -m app.cli pool
```

## Use it for a new role

1. Copy `roles/senior_accountant.yaml` and fill in the form: JD (inline, or `jd_file:` pointing to a PDF
   or text file), must-haves, nice-to-haves, target companies, exclusions, `target_count`, `apply_method`
   (`link`, `email` or `linkedin_cv`) with its `apply_value`, `client_visible`, `language` (`en` or `ar`)
   and `status`.
2. `uv run python -m app.cli intake roles/your_role.yaml` builds the search profile and drafts the templates.
3. `uv run python -m app.cli templates <role_id>` shows them rendered for every application method.
4. `uv run python -m app.cli approve <role_id> --by "Your name"` is the one human step. Use
   `--edit job=my_job.txt` to replace a template first.
5. `uv run python -m app.cli schedule` runs the agent every hour within working hours. You can also use
   `run` from cron.

## Commands

| Command | What it does |
|---|---|
| `intake <file>` | Steps 1-2: build the search profile from the JD and draft the templates |
| `templates <role>` | Show the templates filled in for each application method |
| `approve <role>` | Approve the three templates (the only required human step) |
| `source <role>` | Steps 3-4 only: search, score and write the ranked list to `data/exports/` |
| `run` | Do everything that is due now, within the caps |
| `schedule` | Run hourly in working hours, forever |
| `simulate` | Run the daily loop on a fake clock against the mock LinkedIn |
| `status` | Statuses per role, plus anything that needs a human |
| `set-status <role> open/on_hold/filled` | Stop or resume sourcing for a role |
| `kill on/off` | Kill switch: stop all sending at once |
| `mark-applied <role> <person>` | Email method: record a CV that arrived by email |
| `receipt <role> <person>` | Where every part of each message came from, and the checks it passed |
| `export` | Write the tracking sheet as CSV, and push it to Google Sheets if enabled |
| `pool [--prune]` | Talent pool size and retention |
| `forget <person>` | Delete a person everywhere and never contact them again |
| `webhook` | Receive Unipile webhooks (accepted invites, new messages); the free library polls instead |

Add `--offline` before any command to skip the AI.

## Going live on a test account

Only use a dedicated test account and a few consenting test profiles. Never run mass outreach to real
candidates.

There are two ways to connect the test account. The agent's workflow, caps and pacing are the same for both.

| | Free library (`selfhosted`) | Unipile (`unipile`) |
|---|---|---|
| Cost | $0 | €49 a month minimum (about $55), 7-day trial |
| Login | the account's `li_at` and `JSESSIONID` browser cookies | Unipile connects the account for you |
| Accepts and replies | polled on each run (read-only calls) | webhooks |
| Withdrawing old invites | not supported, do it by hand on LinkedIn | automatic |
| Risk | higher: it calls LinkedIn's private web endpoints directly, which breaks LinkedIn's user agreement, can stop working when LinkedIn changes them, and raises the chance of a restriction | lower, but any automation is against LinkedIn's terms |

1. Pick one:
   - **Free:** `uv sync --extra selfhosted`, log in to the test account in a browser, and copy the `li_at` and
     `JSESSIONID` cookies into `.env` as `LINKEDIN_LI_AT` and `LINKEDIN_JSESSIONID`. The cookie expires when
     you log out, so log in again and update `.env` if runs start failing.
   - **Unipile:** create a Unipile account, connect the LinkedIn test account, and put `UNIPILE_DSN` and
     `UNIPILE_API_KEY` in `.env`.
2. `cp allowlist.example.yaml allowlist.yaml` and list the public ids of the consenting test profiles.
3. Create `config.local.yaml` (gitignored) with:
   ```yaml
   linkedin:
     adapter: selfhosted     # or unipile
     dry_run: false          # true = log every action but send nothing
     allowlist_mode: true    # only the profiles in allowlist.yaml can be contacted
     account_id: <your Unipile account id, or any name for the free library>
     selfhosted:             # free library only, all optional
       regions: {Cairo: "<geo id>"}    # location name -> geo id (the geoUrn number in a LinkedIn people-search URL)
       accept_checks_per_run: 20       # invited people checked for an accept per run
       conversations_per_run: 20       # newest conversations read per run
   ```
4. `uv run python -m app.cli run`, then check `status` and the dashboard.

## Safety defaults (`config.yaml`)

| Setting | Default | Why |
|---|---|---|
| Invitations | 15 a day, 75 a week | LinkedIn's weekly invitation limit is around 100 for most accounts; 75 leaves a margin |
| Profile views | 60 a day | Enough to screen about 50 new profiles a day; heavy viewing is a known automation signal |
| Messages | 25 a day | Covers job messages, follow-ups and answers for several roles |
| Searches | 10 a day | Up to 5 queries per role, for two roles |
| Warm-up | half the caps for the first 14 days | New or quiet accounts are watched more closely |
| Pacing | 45 to 180 seconds between actions, random | Looks like a person working through a list |
| Working hours | Sunday to Thursday, 09:00 to 18:00 Cairo | The Egyptian working week |
| Adaptive safety | caps halved under 35% acceptance after 20 invites; pause under 20% | Low acceptance is LinkedIn's main spam signal |
| Kill switch, dry run, allowlist | available at any time | The team can stop everything instantly |

## Privacy

- Only the profile fields that scoring and messages need are stored: name, headline, location, current
  company, industry, years, education, skills, certifications and experience.
- `.env`, `data/`, `allowlist.yaml`, `config.local.yaml` and `*.csv` are gitignored, so keys and candidate
  data never reach the repo.
- Talent pool profiles are deleted 365 days after they were last read. `forget` deletes a person at once
  and keeps only a one-way hash, so they are never added again.

## Project layout

```
app/
  cli.py            commands
  outreach.py       the state machine: steps 3 to 9, run_once()
  intake.py         step 1: JD -> search profile + facts the agent may state
  templates.py      steps 2 and 5-7: templates, personalisation, message checks
  search.py         step 3: search queries
  scoring.py        step 4: verdicts per criterion -> score + one-line reason
  replies.py        step 8: classify replies, answer from the JD, escalate
  guard.py          caps, pacing, working hours, warm-up, adaptive safety, kill switch
  pool.py           HireLoop talent pool, retention, forget
  receipts.py       message receipts
  sheets.py         CSV / Google Sheets export
  llm.py            Gemini wrapper: JSON schema, retries, rule fallback
  adapters/         mock LinkedIn, free self-hosted library, Unipile
  prompts/          system prompts
roles/              one YAML file per role (the intake form)
fixtures/           32 fictional LinkedIn profiles
dashboard.py        Streamlit dashboard
scripts/            previews and the docs generator
tests/              pytest suite
n8n/                the same agent as n8n workflows (see n8n/README.md); n8n/demo/ is the single-file demo
docs/               design, prompts, costs; Solution_Design.pdf and Prompts_and_Templates.pdf for sharing
```

`uv run python scripts/make_docs.py` regenerates `docs/prompts_and_templates.md` and
`docs/sample_output.md` from the code.
