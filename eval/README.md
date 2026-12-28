# Scoring evaluation on real CVs

Checks how often the agent's scoring agrees with a person, on real CVs instead of the fictional demo profiles.
No LinkedIn account is needed and nobody is contacted.

## 1. Get real CVs (free)

Download the public [Resume Dataset on Kaggle](https://www.kaggle.com/datasets/snehaanbhawal/resume-dataset)
(free Kaggle account). Unzip it and copy `Resume/Resume.csv` into this folder. It has about 2,400 anonymised
CVs in 24 categories, with the columns `ID`, `Resume_str` and `Category`. `Resume.csv` is ignored by git,
so the dataset is never pushed with the repo.

Any other CSV works too: pass `--id-col` and `--text-col` with its column names.

## 2. Pick 30 CVs and label them yourself

```
uv run python scripts/evaluate_scoring.py sample --cvs eval/Resume.csv --out eval/my_labels.csv \
    --categories ACCOUNTANT FINANCE BANKING --n 30
```

Open `eval/my_labels.csv` and, for each CV, type one word in the `label` column:

| label | meaning |
|---|---|
| `good` | you would contact this person for the role |
| `maybe` | borderline |
| `no` | not a fit |

Judge against the role in [roles/accountant.yaml](roles/accountant.yaml): 4+ years of accounting, an
accounting/finance/commerce degree, plus the nice-to-haves. The preview column shows the start of each CV.
For the full text, search the ID in `Resume.csv`. Label all 30 before step 3, so the agent's answer can't
influence yours.

## 3. Let the agent score the same CVs

```
uv run python scripts/evaluate_scoring.py score --cvs eval/Resume.csv --labels eval/my_labels.csv
```

With `GEMINI_API_KEY` in `.env`, this uses the same AI scorer as the agent (30 CVs is 6 calls, well inside the
free tier). Add `--offline` to try the rule fallback. It can't read years of experience from raw CV text, so
it scores lower.

If Gemini is busy (error 503, common on the free tier), each AI call (reading the role and scoring the CVs) is retried up to 4 times with
growing waits. If some CVs still could not be scored by the AI, the script stops without saving anything,
so a result never silently mixes the AI and the backup rules. Run it again a bit later.

The agent's 0-100 score becomes a label the same way the agent decides: 60+ = `good` (it would contact them),
41-59 = `maybe`, 40 or less = `no`.

## What you get

```
Same label as you (good / maybe / no):    ...
Same contact decision (good vs not):      ...
Precision on 'good' (agent's picks right): ...
Recall on 'good' (your picks it found):    ...
Rank correlation (Spearman):              ...
```

Plus a confusion table, `eval/results.csv` with every CV's score, label and the agent's one-line reason,
and `eval/results.json` with the summary. "Same contact decision" is the headline number: how often the
agent and you agree on whether to contact someone.

`sample_cvs.csv` and `sample_labels.csv` are 4 made-up CVs for a quick check that everything runs:
`uv run python scripts/evaluate_scoring.py score --cvs eval/sample_cvs.csv --labels eval/sample_labels.csv`.
