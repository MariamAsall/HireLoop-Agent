# Cost estimate per role (50 candidates)

Prices were checked on 20 December 2026. They change often, so check again before quoting a client.
Sources: [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing),
[Unipile pricing](https://www.unipile.com/pricing-api/),
[linkedin-api (free, MIT)](https://github.com/tomquirk/linkedin-api),
[Sales Navigator pricing](https://salesmotion.io/blog/linkedin-sales-navigator-pricing).

## 1. AI calls for one role

To reach 50 people, the agent screens about 150 profiles. About a third pass the 60-point bar, and some
of those are excluded or already contacted. Assume 25 of the 50 reply.

| Step | Calls | Input tokens per call | Output tokens per call | Input total | Output total |
|---|---|---|---|---|---|
| Intake (JD to search profile) | 1 | 2,000 | 1,000 | 2k | 1k |
| Template drafting | 1 | 2,000 | 1,000 | 2k | 1k |
| Search queries (once a day for about 10 days) | 10 | 1,200 | 600 | 12k | 6k |
| Scoring, 8 profiles per call (150 profiles) | 19 | 6,000 | 4,000 | 114k | 76k |
| Personal line in the connection note | 50 | 1,500 | 100 | 75k | 5k |
| Reply handling (25 replies) | 25 | 2,000 | 300 | 50k | 7.5k |
| **Total** | **106** | | | **≈255k** | **≈97k** |

| Model | Price per 1M tokens (input / output) | Cost per role |
|---|---|---|
| Gemini free tier (used in the prototype) | free, within the daily request limits | **$0** |
| Gemini 3.5 Flash, paid tier | $1.50 / $9.00 | **≈ $1.25** (≈ $2.50 if "thinking" doubles the output) |
| Gemini 3.1 Flash-Lite, paid tier | $0.25 / $1.50 | **≈ $0.21** |

The 106 calls are spread over about 10 working days, roughly 10 a day, which fits the free tier
comfortably. Paid prices are for the closest model listed on the pricing page. `gemini-3.8-flash` itself
was not listed there when this was written. If a role uses the rule fallback for some steps
(`--offline`), the AI cost drops further.

## 2. Tools

| Item | Price | Per role |
|---|---|---|
| LinkedIn Sales Navigator Core for the sender account (needed for invitation notes; see assumption 3) | $119.99 a month, or $89.99 a month billed yearly | see below |
| LinkedIn connection, free option: the open-source `linkedin-api` library (`adapter: selfhosted`) | $0. Higher account risk, see the README | $0 |
| LinkedIn connection, paid option: Unipile API (`adapter: unipile`) | €49 a month minimum (covers up to 10 accounts), then about €5 per account; 7-day free trial | see below |
| Hosting | runs on any laptop or the smallest VM; SQLite, no database server | $0–5 a month |
| Google Sheets, Streamlit, Python libraries | free | $0 |

**How many roles one account can carry.** The cap is 75 invitations a week, about 300 a month. At 50
candidates per role, one sender account can serve about **6 roles a month**. During the 14-day warm-up the
caps are halved, so a new account covers about 3 roles in its first month. Talent pool picks who are
already connections need no invitation at all, so the real number is higher once the pool grows.

## 3. Total per role

| | Monthly fixed cost | Roles per month | Fixed cost per role | AI per role | **Total per role** |
|---|---|---|---|---|---|
| Prototype (free tiers, free library or Unipile trial) | $0 | — | $0 | $0 | **$0** |
| One account, Sales Navigator yearly + free library | ≈ $90 | 6 | ≈ $15 | ≈ $1.25 | **≈ $16** |
| One account, Sales Navigator monthly + free library | ≈ $120 | 6 | ≈ $20 | ≈ $1.25 | **≈ $21** |
| One account, Sales Navigator yearly + Unipile minimum | ≈ $90 + ≈ $55 = $145 | 6 | ≈ $24 | ≈ $1.25 | **≈ $25** |
| One account, Sales Navigator monthly + Unipile minimum | ≈ $120 + ≈ $55 = $175 | 6 | ≈ $29 | ≈ $1.25 | **≈ $30** |
| Five accounts on the same Unipile plan | ≈ 5 × $90 + $55 = $505 | 30 | ≈ $17 | ≈ $1.25 | **≈ $18** |

So the AI is a small part of the cost: about $1 to $3 per role on paid tiers. The real costs are the
LinkedIn seat and the API, and they get cheaper per role as more roles share the same accounts. The free
library removes the API line completely (about $9 less per role on one account), at the price of a higher
risk to the sender account. Compared
with a recruiter spending several hours sourcing and messaging 50 people by hand, the agent costs well
under one hour of recruiter time per role.
