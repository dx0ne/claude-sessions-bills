# claude-cost

A Claude Code plugin that reports **token usage and cost** for your Claude Code
sessions — broken down by project, session, model, or day, with pivot tables and
CSV/JSON export.

It reads the local session transcripts in `~/.claude/projects/**/*.jsonl`, prices
each message's `usage` block against current Claude model rates (input/output plus
the cache read / 5-minute write / 1-hour write tiers), and prints a report.

- Pure Python 3 standard library — **no dependencies**, nothing to install.
- Reads transcripts **read-only**; never modifies anything.
- Prices are list rates and reflect token consumption — useful for accounting even
  if your billing is a flat/subscription plan.

## Install

This repo is a Claude Code plugin **marketplace**. In Claude Code:

```
/plugin marketplace add <github-owner>/claude-sessions-bills
/plugin install claude-cost@claude-sessions-bills
```

(Replace `<github-owner>` with wherever you host this repo.) Then restart or reload
(`/reload-plugins`) when prompted. The `cost` skill becomes available in every
session — invoke it as `/claude-cost:cost`, or just **ask in natural language**
("how much have I spent on Claude Code this week?") and Claude runs it for you.

## Usage

Pass any of these flags after `/claude-cost:cost`:

```
/claude-cost:cost --this session           # the session you're in right now
/claude-cost:cost --this project           # this project: today + all-time total
/claude-cost:cost                          # cost by project + grand total
/claude-cost:cost --by session             # per session (adds a date column)
/claude-cost:cost --by model               # per model
/claude-cost:cost --by day --days 30       # daily, last 30 days
/claude-cost:cost --by day,project         # two-dimension breakdown
/claude-cost:cost --by project,day --pivot # pivot: projects as rows, days as cols
/claude-cost:cost --project myrepo         # filter to one project
/claude-cost:cost --since 2026-06-01       # from a date
/claude-cost:cost --top 15                 # only the biggest N rows
/claude-cost:cost --csv                    # CSV to screen
/claude-cost:cost --csv --out ~/cost.csv   # write CSV file AND print the table
/claude-cost:cost --json                   # JSON
```

You can also run the script directly without the plugin:

```
python plugins/claude-cost/scripts/claude_cost.py --by project,day --pivot
```

### Flags

| Flag | Meaning |
|------|---------|
| `--this session\|project` | Auto-detect the **current** session (newest transcript) or project (working dir) — no id needed. `--this project` prints today + all-time total. |
| `--by DIM[,DIM]` | Group by `project`, `session`, `model`, `day` (comma-separate for multi-dim). Default `project`. |
| `--pivot` | Cross-tab: `--by ROWS,COLS --pivot` puts the first dim on rows, second on columns, cells = cost, with row/column totals. |
| `--project NAME` | Only sessions whose project name contains `NAME`. |
| `--session ID` | Only the session whose id contains `ID` (e.g. an 8-char prefix from `--by session`). |
| `--days N` | Only the last N days. |
| `--since YYYY-MM-DD` | Only on/after this date. |
| `--top N` | Show only the top N rows by cost. |
| `--csv` / `--json` | Machine-readable output instead of a table. |
| `--out FILE` | Write the CSV/JSON to a file (also prints the table to screen). |

Dates are computed in UTC.

## Pricing

Rates live in `plugins/claude-cost/scripts/claude_cost.py` (`DEFAULT_PRICING`,
USD per 1M tokens). To override or add models without editing the script, drop a
`claude_cost_pricing.json` next to it:

```json
{ "claude-some-new-model": { "in": 5.0, "out": 25.0 } }
```

Any model without a known rate is listed separately and counted as $0 rather than
silently dropped.

## How cost is computed

Per assistant message `usage` block:

```
cost = input_tokens        * in_rate
     + output_tokens       * out_rate
     + cache_read_tokens   * in_rate * 0.10
     + cache_write_5m      * in_rate * 1.25
     + cache_write_1h      * in_rate * 2.00
     + web_search_requests * $10 / 1000
```

Assistant turns are de-duplicated by message UUID; `<synthetic>` messages are skipped.

## License

MIT
