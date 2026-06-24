#!/usr/bin/env python3
"""
claude_cost.py — Token usage & cost reporter for Claude Code sessions.

Scans the local Claude Code transcripts (~/.claude/projects/**/*.jsonl), reads the
per-message `usage` blocks, prices them against current Claude model rates, and
reports cost broken down by project / session / model / day.

No third-party dependencies (stdlib only). Cross-platform.

Examples
--------
  python claude_cost.py                      # summary by project + grand total
  python claude_cost.py --by session --top 20
  python claude_cost.py --by model
  python claude_cost.py --by day --days 30
  python claude_cost.py --project claude-sessions-bills --by session
  python claude_cost.py --since 2026-06-01
  python claude_cost.py --json --by project
"""

import argparse
import copy
import glob
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------------------
# Pricing — USD per 1,000,000 tokens (input, output). Cached 2026-06-04.
# Cache writes: 5m TTL = 1.25x input, 1h TTL = 2x input. Cache reads = 0.1x input.
# Override / extend with ~/.claude/tools/claude_cost_pricing.json if desired.
# ---------------------------------------------------------------------------
DEFAULT_PRICING = {
    "claude-fable-5":   {"in": 10.0, "out": 50.0},
    "claude-mythos-5":  {"in": 10.0, "out": 50.0},
    "claude-opus-4-8":  {"in": 5.0,  "out": 25.0},
    "claude-opus-4-7":  {"in": 5.0,  "out": 25.0},
    "claude-opus-4-6":  {"in": 5.0,  "out": 25.0},
    "claude-opus-4-5":  {"in": 5.0,  "out": 25.0},
    "claude-opus-4-1":  {"in": 15.0, "out": 75.0},
    "claude-opus-4-0":  {"in": 15.0, "out": 75.0},
    "claude-sonnet-4-6": {"in": 3.0, "out": 15.0},
    "claude-sonnet-4-5": {"in": 3.0, "out": 15.0},
    "claude-sonnet-4-0": {"in": 3.0, "out": 15.0},
    "claude-haiku-4-5": {"in": 1.0,  "out": 5.0},
    "claude-3-5-haiku": {"in": 0.8,  "out": 4.0},
}
WEB_SEARCH_PER_1K = 10.0  # USD per 1,000 web_search server-tool requests

CACHE_READ_MULT = 0.10
CACHE_WRITE_5M_MULT = 1.25
CACHE_WRITE_1H_MULT = 2.00


def load_pricing():
    pricing = dict(DEFAULT_PRICING)
    override = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "claude_cost_pricing.json")
    if os.path.exists(override):
        try:
            with open(override, encoding="utf-8") as fh:
                pricing.update(json.load(fh))
        except Exception as exc:  # noqa: BLE001
            print(f"warning: could not read {override}: {exc}", file=sys.stderr)
    return pricing


def resolve_rate(model, pricing):
    """Find the best pricing match for a model id; return (rates, matched_bool)."""
    if model in pricing:
        return pricing[model], True
    # tolerate dated suffixes like claude-haiku-4-5-20251001
    for key in pricing:
        if model.startswith(key):
            return pricing[key], True
    return None, False


def parse_ts(raw):
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def project_name(cwd, fallback):
    if cwd:
        return os.path.basename(cwd.rstrip("/\\")) or cwd
    # fallback: mangled dir name like C--repos-foo -> foo-ish
    return fallback


def cost_of_usage(usage, rates):
    """Return (cost_usd, token_breakdown_dict) for one usage block."""
    in_rate = rates["in"] / 1_000_000.0
    out_rate = rates["out"] / 1_000_000.0

    inp = usage.get("input_tokens", 0) or 0
    out = usage.get("output_tokens", 0) or 0
    cread = usage.get("cache_read_input_tokens", 0) or 0

    cc = usage.get("cache_creation") or {}
    c5 = cc.get("ephemeral_5m_input_tokens", 0) or 0
    c1 = cc.get("ephemeral_1h_input_tokens", 0) or 0
    if not cc:
        # older transcripts: only a flat cache_creation_input_tokens (treat as 5m)
        c5 = usage.get("cache_creation_input_tokens", 0) or 0

    cost = (
        inp * in_rate
        + out * out_rate
        + cread * in_rate * CACHE_READ_MULT
        + c5 * in_rate * CACHE_WRITE_5M_MULT
        + c1 * in_rate * CACHE_WRITE_1H_MULT
    )

    stu = usage.get("server_tool_use") or {}
    web = stu.get("web_search_requests", 0) or 0
    cost += web * WEB_SEARCH_PER_1K / 1000.0

    tokens = {
        "input": inp,
        "output": out,
        "cache_read": cread,
        "cache_write": c5 + c1,
        "web_search": web,
    }
    return cost, tokens


def _new_group():
    return {
        "cost": 0.0, "input": 0, "output": 0, "cache_read": 0,
        "cache_write": 0, "web_search": 0, "messages": 0,
        "sessions": set(), "first": None, "last": None,
    }


def anonymize_groups(groups, dims):
    """Replace real project names with stable aliases (project-1 = highest cost).
    Touches the 'project' dimension and the project prefix of 'session' keys;
    model/day are left as-is. Returns a new groups dict."""
    if not any(d in ("project", "session") for d in dims):
        return groups

    def proj_of(val, dim):
        if dim == "project":
            return val
        if dim == "session":
            return val.rsplit(" / ", 1)[0]
        return None

    proj_cost = defaultdict(float)
    for key, g in groups.items():
        for i, d in enumerate(dims):
            p = proj_of(key[i], d)
            if p is not None:
                proj_cost[p] += g["cost"]
    order = [p for p, _ in sorted(proj_cost.items(), key=lambda kv: -kv[1])]
    alias = {p: f"project-{i+1}" for i, p in enumerate(order)}

    def remap(val, dim):
        if dim == "project":
            return alias.get(val, val)
        if dim == "session":
            pfx, sep, sfx = val.partition(" / ")
            return f"{alias.get(pfx, pfx)}{sep}{sfx}"
        return val

    new = defaultdict(_new_group)
    for key, g in groups.items():
        nk = tuple(remap(v, d) for v, d in zip(key, dims))
        ng = new[nk]
        ng["cost"] += g["cost"]
        ng["messages"] += g["messages"]
        ng["sessions"] |= g["sessions"]
        for k in ("input", "output", "cache_read", "cache_write", "web_search"):
            ng[k] += g[k]
        if g["first"] and (ng["first"] is None or g["first"] < ng["first"]):
            ng["first"] = g["first"]
        if g["last"] and (ng["last"] is None or g["last"] > ng["last"]):
            ng["last"] = g["last"]
    return new


def scan(args, pricing):
    base = os.path.expanduser(os.path.join("~", ".claude", "projects"))
    files = glob.glob(os.path.join(base, "**", "*.jsonl"), recursive=True)

    since = parse_ts(args.since + "T00:00:00+00:00") if args.since else None
    if args.days:
        since = datetime.now(timezone.utc) - timedelta(days=args.days)

    groups = defaultdict(_new_group)
    unknown_models = defaultdict(int)
    grand = {"cost": 0.0, "input": 0, "output": 0, "cache_read": 0,
             "cache_write": 0, "web_search": 0, "messages": 0, "sessions": set()}

    for path in files:
        session_id = os.path.splitext(os.path.basename(path))[0]
        dir_fallback = os.path.basename(os.path.dirname(path))
        try:
            fh = open(path, encoding="utf-8")
        except OSError:
            continue
        seen = set()
        with fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if rec.get("type") != "assistant":
                    continue
                uid = rec.get("uuid")
                if uid and uid in seen:
                    continue
                if uid:
                    seen.add(uid)

                msg = rec.get("message") or {}
                usage = msg.get("usage") or {}
                model = msg.get("model") or "unknown"
                if model in ("<synthetic>", "unknown"):
                    continue

                ts = parse_ts(rec.get("timestamp"))
                if since and ts and ts < since:
                    continue

                rates, matched = resolve_rate(model, pricing)
                if not matched:
                    unknown_models[model] += 1
                    rates = {"in": 0.0, "out": 0.0}

                cost, toks = cost_of_usage(usage, rates)
                cwd = rec.get("cwd")
                proj = project_name(cwd, dir_fallback)

                if args.project and args.project.lower() not in proj.lower():
                    continue
                if args.session and args.session.lower() not in session_id.lower():
                    continue

                # compose grouping key across one or more dimensions
                dim_val = {
                    "project": proj,
                    "session": f"{proj} / {session_id[:8]}",
                    "model": model,
                    "day": ts.astimezone(timezone.utc).date().isoformat() if ts else "unknown",
                }
                key = tuple(dim_val[d] for d in args.by)

                g = groups[key]
                g["cost"] += cost
                g["messages"] += 1
                g["sessions"].add(session_id)
                for k in ("input", "output", "cache_read", "cache_write", "web_search"):
                    g[k] += toks[k]
                if ts:
                    if g["first"] is None or ts < g["first"]:
                        g["first"] = ts
                    if g["last"] is None or ts > g["last"]:
                        g["last"] = ts

                grand["cost"] += cost
                grand["messages"] += 1
                grand["sessions"].add(session_id)
                for k in ("input", "output", "cache_read", "cache_write", "web_search"):
                    grand[k] += toks[k]

    return groups, grand, unknown_models, len(files)


def fmt_tokens(n):
    if n >= 1_000_000_000:
        return f"{n/1e9:.2f}B"
    if n >= 1_000_000:
        return f"{n/1e6:.2f}M"
    if n >= 1_000:
        return f"{n/1e3:.1f}K"
    return str(n)


def date_range(first, last):
    if not first and not last:
        return "-"
    f = (first or last).astimezone(timezone.utc).date()
    l = (last or first).astimezone(timezone.utc).date()
    if f == l:
        return f.isoformat()
    return f"{f.isoformat()}..{l.isoformat()}"


DIM_LABEL = {"project": "PROJECT", "session": "PROJECT / SESSION",
             "model": "MODEL", "day": "DAY"}


def sort_rows(items, dims):
    # chronological when a day dimension leads; otherwise biggest cost first
    if dims[0] == "day":
        return sorted(items, key=lambda kv: (kv[0][0], -kv[1]["cost"]))
    return sorted(items, key=lambda kv: -kv[1]["cost"])


def human_report(groups, grand, unknown, n_files, args):
    dims = args.by
    rows = sort_rows(groups.items(), dims)
    if args.top:
        rows = rows[:args.top]

    labels = [DIM_LABEL[d] for d in dims]
    cap = 48 if len(dims) == 1 else 30
    keyws = []
    for i, lab in enumerate(labels):
        w = max([len(lab)] + [len(k[i]) for k, _ in rows]) if rows else len(lab)
        keyws.append(min(w, cap))

    print()
    scope = []
    if args.project:
        scope.append(f"project~='{args.project}'")
    if args.session:
        scope.append(f"session~='{args.session}'")
    if args.days:
        scope.append(f"last {args.days}d")
    if args.since:
        scope.append(f"since {args.since}")
    scope_s = ("  [" + ", ".join(scope) + "]") if scope else ""
    print(f"Claude Code token cost - by {','.join(dims)}{scope_s}")
    print(f"scanned {n_files} session files")
    print()

    show_date = "session" in dims and "day" not in dims
    datew = 23  # fits "YYYY-MM-DD..YYYY-MM-DD"
    datecol = f"  {'DATE':<{datew}}" if show_date else ""

    keypart = "  ".join(f"{lab:<{w}}" for lab, w in zip(labels, keyws))
    metrics = (f"  {'COST':>10}  {'IN':>8}  {'OUT':>8}  "
               f"{'CACHE-R':>8}  {'CACHE-W':>8}  {'MSGS':>6}")
    header = f"{keypart}{datecol}{metrics}"
    print(header)
    print("-" * len(header))
    for key, g in rows:
        parts = []
        for val, w in zip(key, keyws):
            disp = val if len(val) <= w else val[:w-3] + "..."
            parts.append(f"{disp:<{w}}")
        keystr = "  ".join(parts)
        dcol = f"  {date_range(g['first'], g['last']):<{datew}}" if show_date else ""
        print(f"{keystr}{dcol}  ${g['cost']:>9.2f}  "
              f"{fmt_tokens(g['input']):>8}  {fmt_tokens(g['output']):>8}  "
              f"{fmt_tokens(g['cache_read']):>8}  {fmt_tokens(g['cache_write']):>8}  "
              f"{g['messages']:>6}")
    print("-" * len(header))
    total_keyw = sum(keyws) + 2 * (len(keyws) - 1)
    tdcol = f"  {'':<{datew}}" if show_date else ""
    print(f"{'TOTAL':<{total_keyw}}{tdcol}  ${grand['cost']:>9.2f}  "
          f"{fmt_tokens(grand['input']):>8}  {fmt_tokens(grand['output']):>8}  "
          f"{fmt_tokens(grand['cache_read']):>8}  {fmt_tokens(grand['cache_write']):>8}  "
          f"{grand['messages']:>6}")
    print()
    print(f"Grand total: ${grand['cost']:.2f} across "
          f"{len(grand['sessions'])} sessions, {grand['messages']} assistant turns.")
    if unknown:
        print()
        print("note: no pricing for these models (counted as $0):")
        for m, c in sorted(unknown.items(), key=lambda kv: -kv[1]):
            print(f"  {m}  ({c} turns)")
        print("add rates to ~/.claude/tools/claude_cost_pricing.json to include them.")
    print()


def json_report(groups, grand, unknown, n_files, args):
    dims = args.by
    rows = sort_rows(groups.items(), dims)
    if args.top:
        rows = rows[:args.top]
    out = {
        "by": dims,
        "scanned_files": n_files,
        "filters": {"project": args.project, "days": args.days, "since": args.since},
        "groups": [
            {
                "key": dict(zip(dims, k)),
                "cost_usd": round(g["cost"], 4),
                "input_tokens": g["input"],
                "output_tokens": g["output"],
                "cache_read_tokens": g["cache_read"],
                "cache_write_tokens": g["cache_write"],
                "web_search_requests": g["web_search"],
                "messages": g["messages"],
                "sessions": len(g["sessions"]),
                "first": g["first"].isoformat() if g["first"] else None,
                "last": g["last"].isoformat() if g["last"] else None,
            }
            for k, g in rows
        ],
        "total": {
            "cost_usd": round(grand["cost"], 4),
            "input_tokens": grand["input"],
            "output_tokens": grand["output"],
            "cache_read_tokens": grand["cache_read"],
            "cache_write_tokens": grand["cache_write"],
            "messages": grand["messages"],
            "sessions": len(grand["sessions"]),
        },
        "unknown_models": dict(unknown),
    }
    print(json.dumps(out, indent=2))


def csv_report(groups, grand, unknown, n_files, args):
    import csv
    dims = args.by
    rows = sort_rows(groups.items(), dims)
    if args.top:
        rows = rows[:args.top]

    dim_header = {"project": "project", "session": "project_session",
                  "model": "model", "day": "day"}
    key_cols = [dim_header[d] for d in dims]
    npad = len(dims)  # blank key cells on the TOTAL row

    if args.out:
        stream = open(args.out, "w", newline="", encoding="utf-8")
    else:
        stream = sys.stdout
    try:
        w = csv.writer(stream)
        w.writerow(key_cols + ["first", "last", "cost_usd", "input_tokens",
                    "output_tokens", "cache_read_tokens", "cache_write_tokens",
                    "web_search_requests", "messages", "sessions"])
        for key, g in rows:
            w.writerow([
                *key,
                g["first"].astimezone(timezone.utc).date().isoformat() if g["first"] else "",
                g["last"].astimezone(timezone.utc).date().isoformat() if g["last"] else "",
                f"{g['cost']:.4f}",
                g["input"], g["output"], g["cache_read"], g["cache_write"],
                g["web_search"], g["messages"], len(g["sessions"]),
            ])
        w.writerow([
            "TOTAL", *[""] * (npad - 1), "", "", f"{grand['cost']:.4f}",
            grand["input"], grand["output"], grand["cache_read"],
            grand["cache_write"], grand["web_search"], grand["messages"],
            len(grand["sessions"]),
        ])
    finally:
        if args.out:
            stream.close()


def pivot_build(groups, args):
    """Return (rows, cols, cell, rowtot, coltot, grand) for a 2-dim pivot.
    args.by == [row_dim, col_dim]; cell value is cost."""
    cell = defaultdict(lambda: defaultdict(float))
    rowtot = defaultdict(float)
    for (rv, cv), g in groups.items():
        cell[rv][cv] += g["cost"]
        rowtot[rv] += g["cost"]

    rows = [r for r, _ in sorted(rowtot.items(), key=lambda kv: -kv[1])]
    if args.top:
        rows = rows[:args.top]

    coltot = defaultdict(float)
    for r in rows:
        for c, v in cell[r].items():
            coltot[c] += v

    col_dim = args.by[1]
    if col_dim == "day":
        cols = sorted(coltot)                       # chronological
    else:
        cols = [c for c, _ in sorted(coltot.items(), key=lambda kv: -kv[1])]

    grand = sum(rowtot[r] for r in rows)
    return rows, cols, cell, rowtot, coltot, grand


def pivot_report(groups, n_files, args):
    row_dim, col_dim = args.by
    rows, cols, cell, rowtot, coltot, grand = pivot_build(groups, args)

    def fc(v):
        return f"{v:,.2f}" if v else ""

    rlabel = DIM_LABEL[row_dim]
    rw = max([len(rlabel), len("TOTAL")] + [len(r) for r in rows]) if rows else len(rlabel)
    rw = min(rw, 40)

    colw = {}
    for c in cols:
        vals = [fc(cell[r].get(c, 0.0)) for r in rows] + [f"{coltot[c]:,.2f}", c]
        colw[c] = max(len(x) for x in vals)
    totw = max([len("TOTAL"), len(f"{grand:,.2f}")] + [len(f"{rowtot[r]:,.2f}") for r in rows]) if rows else 8

    print()
    scope = []
    if args.project:
        scope.append(f"project~='{args.project}'")
    if args.session:
        scope.append(f"session~='{args.session}'")
    if args.days:
        scope.append(f"last {args.days}d")
    if args.since:
        scope.append(f"since {args.since}")
    scope_s = ("  [" + ", ".join(scope) + "]") if scope else ""
    print(f"Claude Code cost (USD) - {row_dim} x {col_dim}{scope_s}")
    print(f"scanned {n_files} session files")
    if len(cols) > 31:
        print(f"note: {len(cols)} columns - narrow with --days / --since for readability")
    print()

    header = f"{rlabel:<{rw}}" + "".join(f"  {c:>{colw[c]}}" for c in cols) + f"  {'TOTAL':>{totw}}"
    print(header)
    print("-" * len(header))
    for r in rows:
        line = f"{r[:rw]:<{rw}}"
        for c in cols:
            line += f"  {fc(cell[r].get(c, 0.0)):>{colw[c]}}"
        line += f"  {rowtot[r]:>{totw},.2f}"
        print(line)
    print("-" * len(header))
    tline = f"{'TOTAL':<{rw}}"
    for c in cols:
        tline += f"  {coltot[c]:>{colw[c]},.2f}"
    tline += f"  {grand:>{totw},.2f}"
    print(tline)
    print()
    print(f"Grand total: ${grand:,.2f}")
    print()


def pivot_csv(groups, args):
    import csv
    row_dim, col_dim = args.by
    rows, cols, cell, rowtot, coltot, grand = pivot_build(groups, args)

    stream = open(args.out, "w", newline="", encoding="utf-8") if args.out else sys.stdout
    try:
        w = csv.writer(stream)
        w.writerow([row_dim] + cols + ["TOTAL"])
        for r in rows:
            w.writerow([r] + [f"{cell[r].get(c, 0.0):.4f}" for c in cols]
                       + [f"{rowtot[r]:.4f}"])
        w.writerow(["TOTAL"] + [f"{coltot[c]:.4f}" for c in cols] + [f"{grand:.4f}"])
    finally:
        if args.out:
            stream.close()


def _clone_args(args, **over):
    a = copy.copy(args)
    for k, v in over.items():
        setattr(a, k, v)
    return a


def detect_current_project():
    return os.path.basename(os.getcwd().rstrip("/\\")) or os.getcwd()


def detect_current_session():
    """Best-effort current session id: an env var if Claude Code exports one,
    else the most-recently-modified transcript (the one being written now)."""
    for k in ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION"):
        v = os.environ.get(k)
        if v:
            return v
    base = os.path.expanduser(os.path.join("~", ".claude", "projects"))
    newest, best_m = None, -1.0
    for p in glob.glob(os.path.join(base, "**", "*.jsonl"), recursive=True):
        try:
            m = os.path.getmtime(p)
        except OSError:
            continue
        if m > best_m:
            best_m, newest = m, p
    return os.path.splitext(os.path.basename(newest))[0] if newest else None


def this_report(args, pricing):
    if args.this_scope == "project":
        proj = detect_current_project()
        base = _clone_args(args, project=proj, session=None, days=None,
                           since=None, by=["project"])
        _, total, _, nf = scan(base, pricing)
        today = datetime.now(timezone.utc).date().isoformat()
        _, tg, _, _ = scan(_clone_args(base, since=today), pricing)
        label = "project-1" if args.anonymize else proj
        print()
        print(f"Current project: {label}   (scanned {nf} session files)")
        print()
        lab_today = f"Today ({today}):"
        print(f"  {lab_today:<20} ${tg['cost']:>10,.2f}   "
              f"{tg['messages']} turns, {len(tg['sessions'])} sessions")
        print(f"  {'All-time total:':<20} ${total['cost']:>10,.2f}   "
              f"{total['messages']} turns, {len(total['sessions'])} sessions")
        print()
        return

    # --this session
    sid = detect_current_session()
    if not sid:
        print("could not determine the current session", file=sys.stderr)
        sys.exit(1)
    a = _clone_args(args, session=sid, project=None, days=None, since=None,
                    by=["session"])
    groups, grand, unknown, nf = scan(a, pricing)
    if args.anonymize:
        groups = anonymize_groups(groups, a.by)
    human_report(groups, grand, unknown, nf, a)


def main():
    ap = argparse.ArgumentParser(
        description="Report Claude Code token usage & cost from local transcripts.")
    ap.add_argument("--by", default="project",
                    help="group results by one or more of project,session,model,day "
                         "(comma-separated, e.g. --by day,project). default: project")
    ap.add_argument("--project", help="only sessions whose project name contains this")
    ap.add_argument("--session", help="only the session whose id contains this "
                                      "(e.g. an 8-char prefix from --by session)")
    ap.add_argument("--this", dest="this_scope", choices=["session", "project"],
                    help="auto-detect the CURRENT session (newest transcript) or "
                         "project (current directory) and report it; "
                         "--this project shows today + all-time total")
    ap.add_argument("--days", type=int, help="only the last N days")
    ap.add_argument("--since", help="only on/after this date (YYYY-MM-DD)")
    ap.add_argument("--top", type=int, help="show only the top N rows by cost")
    ap.add_argument("--anonymize", action="store_true",
                    help="replace real project names with stable aliases "
                         "(project-1 = highest cost) — for sharing reports/screenshots")
    ap.add_argument("--pivot", action="store_true",
                    help="cross-tab: --by takes exactly two dims (rows,cols), "
                         "cells are cost with row+column totals, e.g. --by project,day --pivot")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of a table")
    ap.add_argument("--csv", action="store_true", help="emit CSV instead of a table")
    ap.add_argument("--out", help="write output to this file (use with --csv/--json)")
    args = ap.parse_args()

    valid = {"project", "session", "model", "day"}
    args.by = [d.strip() for d in args.by.split(",") if d.strip()]
    bad = [d for d in args.by if d not in valid]
    if bad or not args.by:
        ap.error(f"--by: invalid dimension(s) {bad or ['(empty)']}; "
                 f"choose from {sorted(valid)}")
    if args.pivot and len(args.by) != 2:
        ap.error("--pivot needs exactly two dims, e.g. --by project,day --pivot")

    if args.out and not (args.csv or args.json):
        ap.error("--out requires --csv or --json (it selects the file format)")

    pricing = load_pricing()

    if args.this_scope:
        this_report(args, pricing)
        return

    groups, grand, unknown, n_files = scan(args, pricing)
    if args.anonymize:
        groups = anonymize_groups(groups, args.by)

    def show_table():
        if args.pivot:
            pivot_report(groups, n_files, args)
        else:
            human_report(groups, grand, unknown, n_files, args)

    # --- write a machine format to a file ---
    if args.out:
        if args.csv:
            (pivot_csv(groups, args) if args.pivot
             else csv_report(groups, grand, unknown, n_files, args))
            fmt = "CSV"
        else:  # json
            with open(args.out, "w", encoding="utf-8") as fh:
                _stdout = sys.stdout
                sys.stdout = fh
                try:
                    json_report(groups, grand, unknown, n_files, args)
                finally:
                    sys.stdout = _stdout
            fmt = "JSON"
        # also show the table on screen so the file isn't a black box
        show_table()
        print(f"[{fmt} written to {args.out}]")
        return

    # --- stream a machine format to stdout ---
    if args.csv:
        (pivot_csv(groups, args) if args.pivot
         else csv_report(groups, grand, unknown, n_files, args))
    elif args.json:
        json_report(groups, grand, unknown, n_files, args)
    else:
        show_table()


if __name__ == "__main__":
    main()
