# Next Best Call (NBC)

**Tells every salesperson which customer to contact next, what to offer, and why.**

NBC scores each account and product against a set of offer types, ranks the offers inside each account, ranks the accounts for each rep, and gives every rep one prioritized list with a plain-language reason for every suggestion. Reps accept, snooze or decline each suggestion, and a manager dashboard shows whether the list is actually being used.

> **About this repo.** This is a public reference implementation of the ideas behind NBC, written to show the design. It runs on **synthetic data only**. It contains no employer code, data, customer names, product names or real offer types. Every signal, weight, threshold and product name is a `PLACEHOLDER`.

## v1 → v2

| | v1: account digest | v2: per-product worklist |
|---|---|---|
| Unit of suggestion | account | account × product × offer type |
| Delivery | one daily digest per owner (Slack-style) | one ranked worklist per rep (CRM-style) |
| Ranking | accounts by priority | offers inside each account, then accounts per rep |
| Rep actions | taken / not applicable (account-wide) | accept (linked to a deal), snooze 30/60/90 days, decline with a reason, feedback |
| Handled items | account excluded for good | hidden **before** ranking, so the next-best offer moves up; snoozed items return with their history |
| Weights and rules | YAML file | settings tables, editable without a rebuild |
| Ownership | from the input file | refreshed from the account owner on every run |
| Oversight | none | manager dashboard: action rate, time to act, stale items, decline reasons, feedback |
| Command | `nbc digest` | `nbc recommend`, `nbc act`, `nbc dashboard`, `nbc settings` |

Both versions run from the same code, so you can compare them side by side.

## How it works

```
 accounts.csv   signals.csv   products.csv          settings tables (seeded from YAML)
      │              │              │                 weights · gates · policy
      └──────────────┴──────┬───────┘                          │
                            ▼                                   ▼
                  score every account × product × offer type ◄──┘
                            │   (gate off or score 0 → offer doesn't apply)
                            ▼
      hide accepted / declined / still-snoozed suggestions   ◄── suggestion_actions
                            │
                            ▼
        rank offers inside each account → rank accounts per rep (top N)
                            │
                            ▼
     out/<rep>/worklist.md: offers + reason + dated evidence + history
                            │
                            ▼
   rep acts (accept · snooze · decline · feedback) ──► nbc dashboard (manager view)
```

**Judgment vs policy.** Scoring decides which offers fit. Policy (weights, gates, how many accounts and offers to show, when a suggestion is stale) lives in settings tables, so the team can tune it without touching code. In the production system the judgment step is an AI agent that reads account signals, decides which offers apply and writes the reasons. In this repo, deterministic scoring and fixed templates stand in for that step, so everything runs offline and the tests are exact.

## Quick start

```bash
pip install -e ".[dev]"

python -m src.cli generate --seed 42 --out data/            # synthetic CSVs

# v2: per-product worklists
python -m src.cli recommend --data data/ --db out/nbc.sqlite --out out/ --as-of 2026-02-01
python -m src.cli act --db out/nbc.sqlite --suggestion A0011:forms:adoption --owner O01 \
    --action snooze --days 30 --on 2026-02-01
python -m src.cli act --db out/nbc.sqlite --suggestion A0016:core:expansion --owner O01 \
    --action accept --deal D-1001 --on 2026-02-03
python -m src.cli recommend --data data/ --db out/nbc.sqlite --out out/ --as-of 2026-02-10
python -m src.cli dashboard --db out/nbc.sqlite --as-of 2026-03-01

# tune policy without a code change
python -m src.cli settings show --db out/nbc.sqlite
python -m src.cli settings set-rule --db out/nbc.sqlite expansion seat_utilization --weight 2
python -m src.cli settings set --db out/nbc.sqlite offers_per_account 2

# v1: account digest
python -m src.cli digest --data data/ --config config/weights.example.yaml \
    --db out/v1.sqlite --out out/ --top-n 3          # out/<owner_id>/digest.md

ruff check . && pytest -q
```

### Example worklist (synthetic)

```
# Next best calls: O01 (2026-02-01)

| Rank | Account | Priority | Top offer |
|-----:|---------|---------:|-----------|
| 1 | A0011 | 1.093 | adoption (forms) |
| 2 | A0021 | 1.063 | adoption (forms) |
| 3 | A0016 | 1.039 | expansion (core) |

## 2. A0021
1. **adoption – forms** (score 0.798, id `A0021:forms:adoption`)
   forms usage score is 93/100 with 84 active users. Top drivers: usage_score (+0.56), ...
   Evidence: forms usage snapshot 2026-01-07; account data as of 2026-02-01.
2. **expansion – forms** (score 0.666, id `A0021:forms:expansion`)
   53% of 158 forms seats are in use; account ARR $130,000. ...
```

## Suggestion lifecycle (v2)

| Action | Rule | Effect on the next run |
|---|---|---|
| accept | must be linked to an open deal (`--deal`) | hidden for good |
| snooze | 30, 60 or 90 days | hidden until the date, then back with its history |
| decline | must give a reason from a fixed list | hidden for good; reason counted on the dashboard |
| feedback | free-text note | never hides anything; shown on the dashboard for tuning |

The latest accept, snooze or decline decides a suggestion's state. Suggestion IDs are `account:product:offer_type`, and each suggestion belongs to the account's current owner, so a reassigned account moves its suggestions with it.

## Manager dashboard (v2)

Per rep: suggestions shown, how many were acted on, action rate, accepted / snoozed / declined, median days from first shown to first action, and stale suggestions (still on the list, untouched for `stale_days`). It also lists decline reasons and the latest feedback notes.

## Scoring rules (shared by v1 and v2)

v2 scores each product separately: `seat_utilization` and `usage_score` come from the product's own row in `products.csv`, and the other signals come from the account. Offers that are gated off or score 0 don't apply. Account priority is `top + 0.3·second + 0.1·third` over the account's visible offers.


| Rule | Behaviour | Source |
|---|---|---|
| Score | `Σ normalize(value) × weight` over enabled rules | spec |
| Weight normalization | enabled weights are rescaled to sum (by absolute value) to 1 within each type, so every type scores on the same scale. Turn off with `normalize_weights: false` | decided |
| bool | true → 1, false → 0 | spec |
| money | `value / 100000`, optionally capped with `money_cap` (default `null` = no cap) | spec + decided |
| percent | `value / 100` | spec |
| renewal | `days ≤ 0 → 1`, else `min(1, K / days)`, K = 60 | decided; K is PLACEHOLDER |
| Gate | gate false **or missing** → type score is exactly 0 | spec + decided |
| Missing signal | contributes 0 | decided |
| Account-level signals | `arr`, `usage_score`, `days_to_renewal`, and `seat_utilization = min(100, active/seats × 100)`, which is 0 when seats = 0 | decided |
| MIN_VALUE | drop the account if `arr < min_value` (missing arr counts as 0) | decided; value is PLACEHOLDER |
| Priority | `top + 0.3·second + 0.1·third` of the type scores | spec |
| Order | priority desc, then `account_id` asc | spec |
| Best type tie | opportunity type name asc | implementation detail |
| Dedup | one row per account, best type only | spec |
| Score floor | none: an owner with few candidates still gets a full top N, even if some scores are 0 | decided |
| Feedback | any `taken` / `not_applicable` row excludes the account for **all** owners, permanently | spec + decided |


## Settings (v2)

`nbc recommend` seeds the settings tables from `config/weights.example.yaml` on its first run. After that the database is the source of truth.

| Table | Holds |
|---|---|
| `settings` | `min_value`, `renewal_k`, `money_cap`, `top_n`, `normalize_weights`, `offers_per_account`, `stale_days` |
| `setting_signals` | each signal's kind: bool, money, percent, renewal |
| `setting_offer_types` | offer types and their gate signal |
| `setting_rules` | weight and on/off flag per (offer type, signal) |

## Project layout

```
data/generate_dummy.py   seeded synthetic accounts, signals and per-product usage
src/ingest.py            load CSVs and YAML config
src/scoring.py           normalization and per-type scoring
src/ranking.py           v1 account ranking (and the shared priority formula)
src/digest.py            v1 digest output        src/feedback.py   v1 feedback
src/products.py          v2 per-product usage
src/recommend.py         v2 offers, in-account ranking, per-rep ranking
src/lifecycle.py         v2 accept / snooze / decline / feedback and ownership
src/settings.py          v2 settings tables
src/worklist.py          v2 rep worklists with reasons, evidence and history
src/dashboard.py         v2 manager dashboard
src/cli.py               all commands
sql/schema.sql           SQLite schema (v1 and v2 tables)
```

## Tests

102 tests cover scoring and normalization, gates, v1 ranking and feedback, per-product offers, hiding before ranking, the lifecycle rules (deal required, reasons required, snooze return with history, latest state wins), automatic ownership, settings round-trip and live rule changes, dashboard metrics, and determinism end to end.

## Non-goals

No real data, warehouse connectors, CRM or chat integrations, LLM calls, model training or contact discovery. Those belong to the production system; this repo shows the ranking, lifecycle and governance design they plug into.

## License

MIT. See [LICENSE](LICENSE).
