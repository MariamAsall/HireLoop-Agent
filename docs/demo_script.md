# Demo script (about 12 minutes)

Before the meeting:
- Run `uv run pytest -q` (everything passes) and `uv run python -m app.cli reset`.
- Have two terminals open in the repo, and the dashboard ready in a browser tab.
- Check the Gemini key with one AI command, such as `templates`. If the network is bad, add `--offline`
  to every command. The flow and the output are the same, just built by the rules.
- Keep the backup recording (see the end) on the laptop in case the live run fails.

## 1. The problem and the design (2 min)

Open `docs/solution_design.md` and show the architecture diagram. Say: one form per role, one approval,
then the agent works alone every working day, inside safety limits.

## 2. Intake and the one human step (2 min)

```bash
cat roles/senior_accountant.yaml | head -25
uv run python -m app.cli intake roles/senior_accountant.yaml
uv run python -m app.cli templates nile-senior-accountant
uv run python -m app.cli approve nile-senior-accountant --by Mariam      # shows the templates, type y
```

Point out:
- The facts block has `salary: null`, so the agent will never invent a salary.
- The same three templates are shown for each of the three application methods.
- The connection note stays under 200 characters.
- The client stays confidential: "a leading FMCG manufacturer".

## 3. Search, score and rank (2 min)

```bash
uv run python -m app.cli source nile-senior-accountant
```

Show `data/exports/ranked_nile-senior-accountant.md` (also in `docs/sample_output.md`): 23 ranked
candidates, each with a one-line reason. Point out that the two people at the client and its sister
company were removed, and that anyone who fails a must-have is capped at 40.

## 4. Twelve working days in one minute (2 min)

```bash
uv run python -m app.cli --offline simulate --fresh --days 12
```

While it runs, narrate what happens:
- Invitations arrive at random intervals, only between 09:00 and 18:00, Sunday to Thursday, within 15 a day.
- Job messages go out once invitations are accepted.
- Questions are answered from the JD. Ahmed asks about salary, and it is flagged for a human.
- Salma says no and is stopped for good.
- Follow-ups go out after 2 working days, then no response is marked.

Expected ending: `applied 7` for the Senior Accountant role, and "Needs a human: Ahmed Tarek: salary is
not in the JD".

## 5. Dashboard and receipts (2 min)

```bash
uv run streamlit run dashboard.py
uv run python -m app.cli receipt nile-senior-accountant "Mariam Fathy"
```

Show:
- The per-role metrics and one status per candidate.
- The "needs a human" list.
- The kill switch: turn it on, run `uv run python -m app.cli run`, and show that nothing is sent.
- A message receipt: every word traced to the role file, the JD or the profile, plus the checks it passed.

## 6. The talent pool (1 min)

```bash
uv run python -m app.cli --offline intake roles/pharos_senior_accountant.yaml
uv run python -m app.cli --offline approve pharos-senior-accountant --yes --by Mariam
uv run python -m app.cli --offline simulate --days 10 --start 2027-01-17T09:00
```

Point to the line "talent pool: 24 known profiles scored, 10 picked, LinkedIn search skipped". It means a
second client's role was filled with no searches and no invitations, and people who are already connected
are greeted as "good to be in touch again".

## 7. Safety and costs (1 min)

Show the safety table in the README and the summary in `docs/cost_estimate.md`. If there's time, mention
that the live test-account switch is a single `config.local.yaml` file with `adapter: unipile`, dry run
and allowlist mode.

## Backup recording

Record the steps above once, the day before. Use any screen recorder, for example OBS or the built-in
recorder on your laptop. Keep it on the laptop and on a USB stick. If something fails live, say so,
switch to `--offline`, and fall back to the recording only if that also fails.
