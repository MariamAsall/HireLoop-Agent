# Solution design: HireLoop AI recruiter agent

## 1. What it does

A HireLoop team member fills in one form per role: the JD, must-haves, nice-to-haves, target companies or
industries, exclusions, the number of candidates, the application method, whether the client is named,
and the role status. They approve three message templates once. From then on, every working day, the agent
finds new candidates, invites them within safe limits, sends the job details when they accept, follows up
once, answers simple questions from the JD, flags anything it can't answer, and keeps one status per
person on a dashboard. It stops sourcing when the role is marked Filled or On hold, and resumes when it
is reopened.

## 2. Architecture

```
 roles/*.yaml (intake form)          config.yaml (caps, pacing, hours)        .env (keys, never committed)
        |                                     |
        v                                     v
  intake.py ──> templates.py ──(team approves once)──> outreach.py  run_once(), every hour in working hours
  JD -> search      draft 3 templates                      |
  profile + facts                                          |-- pool.py      HireLoop's talent pool first
                                                           |-- search.py    LinkedIn queries
                                                           |-- scoring.py   verdicts -> score + reason
                                                           |-- templates.py fill + check each message
                                                           |-- replies.py   classify, answer, escalate
                                                           |-- guard.py     every LinkedIn action goes through here
                                                           v
                                              adapters/  mock (demo) | selfhosted (free) | unipile (paid)
                                                           |
                       SQLite (data/recruiter.db) <────────┘──> dashboard.py (Streamlit), sheets.py (CSV / Google Sheet)
```

- **Language and runtime:** Python 3.12 with uv, one SQLite file, and APScheduler for the hourly run.
  Nothing has to be hosted. A laptop or a small VM is enough for a prototype.
- **AI model:** Google Gemini Flash (`gemini-3.8-flash`, free tier) behind one wrapper, `app/llm.py`. Every
  call asks for JSON that matches a Pydantic schema. It is throttled for the free tier (one call every
  13 s) and retried once on 429 or 503. If anything still fails, the step uses plain rules instead, so
  an outage slows the agent down but never stops it or lets a bad message out.
- **LinkedIn access:** an adapter interface with two implementations. The mock serves 32 fictional
  profiles with scripted behaviour (accepts, declines, questions, CVs). The Unipile adapter uses Unipile's
  REST API and webhooks on a dedicated test account. The rest of the code can't tell which one is in use.
- **State:** one row per person per role, with a single status that only moves forward:
  found → invited → connected → messaged → followed_up → replied → applied. The end states are
  not_interested, no_response, withdrawn and skipped. Every message sent is stored with its receipt.

## 3. How each step works

| Step | How | AI or code |
|---|---|---|
| 1. Intake | The JD (text or PDF) and the form become a search profile (titles, skills, years, locations, degree, must-haves, nice-to-haves) plus a **facts block**: the only things the agent may say about the role. A missing salary stays `null`, so the agent never invents one. | AI, rule fallback |
| 2. Approval | The agent drafts the connection note, job message and follow-up with placeholders. `templates` shows them filled in for each application method, and `approve` (optionally with edits) unlocks sending. Nothing is sent before that. | AI draft, human approval |
| 3. Search | **Talent pool first:** people HireLoop already screened are re-scored for the new role at no LinkedIn cost. If they aren't enough, up to 5 queries are built (keywords, Boolean string, location, company filter), for example Big 4 audit seniors and FMCG accountants. | AI, rule fallback |
| 4. Score and rank | Exclusions go first: the client, its sister companies, the exclusion list, anyone already contacted for this role or another role of the same client, and anyone who said no in the last 90 days. The AI gives yes/no/unknown per criterion with evidence. **Code computes the score**: must-haves 60, nice-to-haves 30, target company 10, and a failed must-have caps it at 40. Candidates at 60 or above are picked, best first, up to the target. | AI verdicts (8 profiles per call), code score |
| 5. Connection request | The approved note, with one personal line (`{hook}`) from the profile, such as "your move from EY to PepsiCo Egypt". The AI may write only that line. Code checks that every name in it appears in the profile, and that the note fits the 200-character limit, contains no link and doesn't name a confidential client. If the AI's line fails, a rule-built line is used. | AI slot, code checks |
| 6. Job message | Sent when the invitation is accepted. It carries the facts block and the call to action for the role's method: the HireLoop link, the email address, or "reply here with your CV". | Code |
| 7. Follow-up | One follow-up 2 working days (Sunday to Thursday) after the job message. Then the status becomes no_response after 3 more working days. Invitations that aren't accepted are withdrawn after 21 days. | Code |
| 8. Replies | Each reply is classified as interested, not interested, question, or CV sent. "Not interested" stops all messages to that person for every role of this client for 90 days. Questions about location, hours, role type, team and benefits are answered **only from the facts block**. Salary and anything else are flagged for a human. A CV in the chat is logged and the person is marked applied. | AI, rule fallback |
| 9. Tracking | Streamlit dashboard: per-role invites, acceptance rate, reply rate and applications; every candidate's status; what needs a human; controls (approve, role status, kill switch); and message receipts. The `export` command writes a CSV and can push it to a Google Sheet. | Code |

**Several roles for one client.** Roles share the daily invitation budget in proportion to how many people each still needs. A person found for two
roles goes to the one where they score higher. Once someone has been contacted for one role, no other role
of that client will contact them.

## 4. LinkedIn approach, risks and how they're reduced

| Option | Verdict |
|---|---|
| Official LinkedIn APIs | People search and messaging are only open to approved Talent Solutions partners. Not available to a prototype. |
| Browser agent (Playwright or an AI browser) | Fragile when the page changes, slow, and it looks like automation (headless browsers, odd timing). Highest ban risk. |
| No-code tool (n8n or Make with a LinkedIn plug-in) | Quick to set up, but the caps, pacing, approvals and checks would be hard to control and test. |
| **Unipile API (paid option)** | It acts through the account's own session, gives a clean REST API for search, profiles, invitations, messages and webhooks, and has a free trial. All the logic stays in our own tested code. |
| **Open-source `linkedin-api` library (free option)** | Same adapter interface, no monthly fee. It uses the account's session cookie against LinkedIn's private web endpoints, so it breaks with LinkedIn changes more often, has no webhooks (the adapter polls with read-only calls) and cannot withdraw invitations. Higher ban risk than Unipile. |

**Risk.** Any automation, Unipile and the free library included, is against LinkedIn's user agreement. An account can be
restricted or banned. Here is how each part of the risk is reduced:

- **Volume:** configurable daily and weekly caps that start below LinkedIn's known limits (see the README
  table), plus half caps for the first 14 days of a new account.
- **Behaviour:** random pauses of 45 to 180 seconds between actions, only within Sunday to Thursday
  09:00–18:00 Cairo time, and never more than one invitation or message to a person per role, beyond the
  single follow-up.
- **Signals:** *adaptive safety* watches the acceptance rate, which is LinkedIn's main spam signal. After
  20 invitations, the caps are halved if fewer than 35% have been accepted, and sending pauses if fewer
  than 20% have. A LinkedIn warning from the adapter also pauses everything.
- **Control:** a kill switch on the dashboard and in the CLI, a dry run mode that logs actions without
  sending, and an allowlist mode that only contacts consenting test profiles.
- **Account:** a dedicated sender account, not a team member's personal profile, so a restriction hurts
  nobody's own network.

## 5. Message quality

- **Human and specific:** short templates in a recruiter's voice, each with one true detail from the
  profile. English by default, with an Arabic version written in Egyptian Arabic. Arabic facts come from
  translations the team wrote in the role file, so facts are never machine-translated on the fly.
- **Never invents:** the AI fills only `{hook}`. Every fact, number and link comes from the role file or the
  JD's facts block. Before sending, each message is checked for the note's character limit, a
  confidential client's name or a sister company's, numbers that aren't in the JD or profile, and links
  other than the role's own.
- **Receipts:** for every message sent, a receipt records where each part came from (the role file, the JD,
  a profile field or the AI) and which checks it passed. `receipt <role> <person>` or the dashboard shows
  it, so the team can see exactly why a candidate received each word.

## 6. Data privacy

The agent stores only the profile fields that scoring and the personal line need. Keys live in `.env`.
Candidate data lives in `data/`. The allowlist and local config files are gitignored. Talent pool
profiles are deleted 365 days after they were last read. `forget` deletes a person everywhere and keeps a
one-way hash so they are never added again. The demo uses fictional profiles only.

## 7. What's different from existing tools

Existing AI recruiting tools mostly focus on search quality, or on sending sequences at volume. This
agent adds four things built around HireLoop's own situation:

1. **HireLoop's talent pool first.** Every screened profile is kept (with retention rules) and re-scored
   for new roles before LinkedIn is searched. In the demo, a second client's role was filled from the pool
   with 0 searches, 0 profile views and 0 invitations. People who are already connected are greeted as
   such ("good to be in touch again"), not with "thanks for connecting".
2. **Message receipts.** Every message can be traced word by word to its sources, which builds trust with
   the team and with clients.
3. **Adaptive safety.** Caps tighten on their own when acceptance drops, before LinkedIn has a reason to act.
4. **Built for Egypt.** Sunday to Thursday working days, Cairo hours, Egyptian Arabic templates, confidential
   client descriptions, and all three of HireLoop's application methods.

## 8. Assumptions

1. The candidate number is the total active outreach per role (e.g. 40), topped up daily as people decline
   or don't respond.
2. Exclusions match the current employer only. Past employers are allowed.
3. The sender account has Premium or Sales Navigator, because free accounts allow only about 5 invitation
   notes a month. Fallback (`invite_notes: false`): invite without a note and move the personal line into
   the job message.
4. "2 days" means 2 working days, Sunday to Thursday, Cairo time.
5. Invitations that aren't accepted are withdrawn after 21 days.
6. A "no response" status was added. It is set 3 working days after the follow-up if there is still no reply.
7. Personalisation vs one-time approval: templates are approved once with one personal-line slot. The AI
   fills only that slot, and code checks it.
8. Two roles for the same client: a candidate is contacted for one role only, the one where they score
   higher.
