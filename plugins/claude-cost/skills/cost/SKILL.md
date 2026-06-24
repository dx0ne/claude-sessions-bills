---
name: cost
description: Report Claude Code token usage and cost from local session transcripts — broken down by project, session, model, or day, with pivot tables and CSV/JSON export. Use when the user asks how much they have spent on Claude Code, token usage, cost by project/day, a billing breakdown, or to export usage to CSV.
---

# Claude Code cost reporter

Run the bundled reporter and present the result. The script needs only Python 3
(standard library) and reads `~/.claude/projects/**/*.jsonl` read-only.

Run this, passing the user's arguments through verbatim (default to a by-project
summary when none are given):

```
python "${CLAUDE_PLUGIN_ROOT}/scripts/claude_cost.py" $ARGUMENTS
```

`${CLAUDE_PLUGIN_ROOT}` is substituted with this plugin's absolute install path, so
the command resolves the bundled script regardless of where the plugin lives.

Present the script's output, then add one or two lines of plain-language takeaway
(the biggest cost driver, a daily trend, a model dominated by cache, etc.). Do not
re-run the script repeatedly — it scans every transcript and is the source of truth.

Translate the user's intent into flags rather than guessing:

- "cost today" → `--since <today's date>`; "this week" → `--days 7`
- "by session" → `--by session` (adds a DATE column)
- "by model" → `--by model`; "by day" → `--by day`
- "project X by day" → `--by day,project`
- "pivot / matrix, projects as rows and days as columns" → `--by project,day --pivot`
- "just project X" → `--project X`
- "this / current session" → `--this session` (auto-detects the active session — no id needed)
- "this / current project" → `--this project` (auto-detects from the working dir; prints today + all-time total)
- a specific session by id → `--session <id>` (e.g. its 8-char prefix from `--by session`)
- "export / save to csv" → `--csv` (to screen) or `--csv --out <file>` (writes the
  file AND prints the table); `--json` for JSON
- "share this without exposing repo names / for a screenshot" → add `--anonymize`
  (project names become `project-1`, `project-2`, … by cost; numbers stay real)

Full flag reference: `python "${CLAUDE_PLUGIN_ROOT}/scripts/claude_cost.py" --help`.
