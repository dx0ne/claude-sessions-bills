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
/plugin marketplace add dx0ne/claude-sessions-bills
/plugin install claude-cost@claude-sessions-bills
```

Then restart or reload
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
| `--anonymize` | Replace project names with stable aliases (`project-1` = highest cost) — for sharing reports or screenshots. |

Dates are computed in UTC.

## Example output

Real usage, with `--anonymize` so project names are aliased while every number is
genuine.

`/cost` — cost by project:

```text
Claude Code token cost - by project
scanned 295 session files

PROJECT          COST        IN       OUT   CACHE-R   CACHE-W    MSGS
---------------------------------------------------------------------
project-1  $   915.19     3.68M     3.38M   950.40M    43.18M    6929
project-2  $   419.66     1.05M     2.92M   404.15M    16.62M    4143
project-3  $   121.00    167.9K    820.1K   101.11M     4.91M     672
project-4  $   117.39    347.6K     1.02M    92.43M     4.45M     934
project-5  $    93.20    159.8K    965.0K    96.70M     1.99M     724
project-6  $    72.49    210.3K    561.1K    61.85M     2.65M     450
project-7  $    68.07     2.47M    362.7K    17.00M     6.00M     539
project-8  $    67.59     64.2K    245.2K    82.44M     2.08M     256
---------------------------------------------------------------------
TOTAL      $  2192.62     9.28M    12.93M     2.04B    93.37M   17153

Grand total: $2192.62 across 286 sessions, 17153 assistant turns.
```

`/cost --by project,day --pivot` — a project × day matrix with row and column totals:

```text
Claude Code cost (USD) - project x day  [last 5d]
scanned 295 session files

PROJECT    2026-06-22  2026-06-23  2026-06-24   TOTAL
-----------------------------------------------------
project-1       17.52       65.17       38.32  121.00
project-2                               67.59   67.59
project-3       27.30       13.54               40.84
project-4        0.16       10.08        2.66   12.90
project-5        0.69        2.63        5.14    8.46
-----------------------------------------------------
TOTAL           45.66       91.42      121.62  258.70
```

`/cost --by model` — where the spend actually goes (cache reads are billed at 0.1×):

```text
MODEL                            COST        IN       OUT   CACHE-R   CACHE-W    MSGS
-------------------------------------------------------------------------------------
claude-opus-4-8            $  1466.24     8.61M     9.38M     1.30B    62.90M   11075
claude-opus-4-7            $   630.43    431.7K     3.12M   665.56M    26.92M    4979
claude-fable-5             $    83.45    227.3K    296.5K    38.00M     1.75M     399
claude-sonnet-4-6          $     9.58       535     88.7K    17.57M    792.3K     469
claude-haiku-4-5-20251001  $     2.93       912     32.9K    15.04M     1.01M     231
-------------------------------------------------------------------------------------
TOTAL                      $  2192.62     9.28M    12.93M     2.04B    93.37M   17153
```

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
