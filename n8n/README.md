# Recruiter agent in n8n

The same agent as the Python project, built as n8n workflows. It runs on fictional LinkedIn profiles, so nobody is contacted. It uses n8n's built-in **Data Tables** as the database, so you don't need Google Sheets or any other service to try it.

| File | Workflow | Brief steps |
|---|---|---|
| `0_setup.json` | **0. Setup (run once)**: creates the 5 tables, the settings row and 2 approved demo roles | – |
| `1_intake_approval.json` | **1. Intake + one-time approval**: a form for the JD, an AI-drafted search profile, then a review page where the team approves the 3 messages once | 1, 2 |
| `2_daily_sourcing_invites.json` | **2. Daily sourcing + invites**: hourly, Sun–Thu 9–18 Cairo time. Searches, removes the client, sister companies, exclusions and anyone already approached, scores, picks up to the target, and sends invites within the caps | 3, 4, 5 |
| `3_linkedin_events_replies.json` | **3. LinkedIn events**: a webhook for accepts and replies. A clear "no" stops all messages, a CV counts as applied, questions are answered from the JD only, and anything else is flagged | 6, 8 |
| `4_job_messages_followups.json` | **4. Job messages + follow-ups**: sends the job message after an accept (with the right application step) and one follow-up after 2 working days, then marks "no response". Invites older than 21 days are withdrawn | 6, 7 |
| `5_tracking_dashboard.json` | **5. Tracking**: an HTML dashboard with one status per candidate, rates, the ranked list, "needs a human" and messages with receipts. It has pause/resume and role open/on hold/filled buttons, plus an optional Google Sheet sync | 9 |
| `helper_mock_linkedin.json` | Demo only: the 32 fictional people who accept, reply and apply | – |
| `helper_demo_driver.json` | Demo only: moves a fake clock through 12 days in about 2 minutes | – |

## Setup (about 5 minutes)

1. Use n8n 1.120 or newer (n8n 2.x is fine, and so is n8n Cloud). Data Tables must be available.
2. **Import** all 8 files: *Workflows → Create → Import from file*, one at a time.
3. Open **0. Setup** and click **Execute workflow** once. This creates the tables `ra_settings`, `ra_roles`, `ra_candidates`, `ra_messages` and `ra_actions`.
4. Open the `ra_settings` table (*Overview → Data tables*):
   - `base_url` must be your n8n address. The default is `http://localhost:5678`. On n8n Cloud, use `https://<you>.app.n8n.cloud`.
   - `dashboard_key` is the password for the dashboard.
   - The caps are in this table too: `invites_per_day` 15, `invites_per_week` 75, `messages_per_day` 25, `views_per_day` 60, `min_score` 60.
5. **Publish (activate)** these workflows: 1, 2, 3, 4, 5 and *mock LinkedIn people*. Their webhooks and the form only work once they're published.
6. Optional: add Gemini. Create a **Header Auth** credential with Name `x-goog-api-key` and Value set to your free Gemini key. Select it in the three Gemini nodes: *draft search profile* (1), *verdicts for each role* (2) and *read the reply* (3).
   Without a key, every AI step falls back to rules and the flow still runs.

## Run the demo

1. Open **Demo helper: run 12 days in 2 minutes** and click **Execute workflow**.
2. When it finishes, the **Result** node shows the statuses per role and the dashboard link:
   `http://localhost:5678/webhook/ra-dashboard?key=<dashboard_key>`
3. To add a new role live, open workflow 1's **Production URL** (`/form/ra-intake`), fill it in and approve the messages. Run the demo driver again and the new role is included.
4. After the demo, clear `demo_clock` in `ra_settings` so the agent goes back to the real time.

On my test run (3 roles, rules only, no AI key):
- **Senior Accountant**: 13 invited, 12 accepted, 7 replied, 5 applied.
- **Financial Analyst**: 8 invited, 3 applied.
- **Arabic Treasury Accountant role, CV on LinkedIn**: 4 applied.
- One salary question was flagged for a human. Every workflow execution succeeded.

## Rules carried over from the Python agent

- **The AI never sets the score.** It answers yes, no or unknown for each criterion. Code then computes the score: must-haves 60 (unknown counts half), nice-to-haves 30, target company or industry 10. A failed must-have caps the score at 40. You need 60 to be invited.
- **The AI writes only the `{hook}` line.** The rest of each message is the approved template. Before anything is sent, code checks it:
  - the 200-character limit;
  - no unfilled placeholders;
  - no confidential client or sister-company name;
  - no number that isn't in the JD or the profile;
  - no link in a connection note.
  If a check fails, the message goes to "needs a human" and is not sent.
- **One person, one role per client.** Nobody is messaged twice for the same role. People who said "not interested" are skipped for 90 days. Nobody gets two open conversations at once.
- **Safety:**
  - kill switch;
  - working hours only;
  - daily and weekly caps;
  - invites spread across the day;
  - invites halved automatically if fewer than 20% are accepted;
  - 90 s between live invites and 45 s between live messages.
- **Privacy:** data stays inside your n8n, and the dashboard needs the key.

## Going live (only with consenting test profiles)

The Unipile nodes are disabled on purpose. To use them:
1. Add a Header Auth credential with `X-API-KEY` set to your Unipile key.
2. Fill in `unipile_dsn` and `unipile_account_id` in `ra_settings` and set `linkedin_mode` to `unipile`.
3. Enable *Unipile search*, *Send invite* and *Send message*, and swap the mock search for the Unipile result.
4. In Unipile, point the `new_relation` and `message_received` webhooks at `<base_url>/webhook/ra-events`.
5. Unpublish the mock LinkedIn helper.
