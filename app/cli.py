"""Command line for the recruiter agent. Run `python -m app.cli --help`."""
from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import templates as tpl
from .adapters import make_adapter
from .clock import CAIRO, Clock
from .config import ROOT, llm_enabled, load_allowlist, load_config, load_role_file
from .db import connect, set_setting
from .guard import Guard
from .intake import intake, load_role, save_role
from .llm import LLM
from .outreach import Agent

STATUS_ORDER = ["found", "invited", "connected", "messaged", "followed_up", "replied", "applied",
                "not_interested", "no_response", "withdrawn", "skipped"]


def context(args, clock: Clock | None = None):
    over = {}
    if getattr(args, "offline", False):
        over["llm"] = {"enabled": False}
    cfg = load_config(args.config, over)
    clock = clock or Clock()
    conn = connect(cfg["storage"]["db_path"])
    adapter = make_adapter(cfg, conn, clock)
    guard = Guard(cfg, conn, clock, load_allowlist(), adapter.is_test_double)
    llm = LLM(cfg, llm_enabled(cfg))
    return cfg, conn, clock, adapter, guard, llm, Agent(cfg, conn, clock, adapter, guard, llm)


def cmd_intake(args):
    cfg, conn, clock, _, _, llm, _ = context(args)
    role = load_role_file(args.role_file)
    prof = intake(role, llm)
    save_role(conn, role, prof, clock.now())
    r = load_role(conn, role["id"])
    tpl.save_drafts(conn, role["id"], tpl.draft(r, llm, cfg))
    print(f"Role '{role['id']}' saved ({llm.label}).")
    print(json.dumps({k: v for k, v in prof.model_dump().items() if k != "facts"}, indent=1, ensure_ascii=False))
    print("\nFacts the agent may state:\n" + prof.facts.model_dump_json(indent=1))
    print(f"\nTemplates drafted. Review with:  python -m app.cli templates {role['id']}")


def sample_candidate(conn, role) -> tuple[dict, list[str]]:
    from .scoring import hooks
    row = conn.execute("SELECT c.*, rc.hook FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
                       "WHERE rc.role_id=? ORDER BY rc.score DESC LIMIT 1", (role["id"],)).fetchone()
    if row:
        from .db import candidate_dict
        return candidate_dict(row), json.loads(row["hook"] or "[]")
    fake = {"public_id": "sample", "name": "Mariam Fathy", "current_company": "PepsiCo Egypt",
            "experience": [{"company": "PepsiCo Egypt", "title": "Senior Accountant"},
                           {"company": "EY", "title": "Audit Senior"}], "certifications": ["CMA"]}
    return fake, hooks(fake)


def cmd_templates(args):
    cfg, conn, *_rest = context(args)
    role = load_role(conn, args.role_id)
    stored = tpl.load_templates(conn, role["id"])
    cand, hooks = sample_candidate(conn, role)
    methods = [args.method] if args.method else ["link", "email", "linkedin_cv"]
    for kind in tpl.KINDS:
        t = stored[kind]
        print(f"\n=== {kind.upper()}  ({'approved by ' + t['approved_by'] if t['approved_at'] else 'NOT APPROVED'})")
        print("--- template:\n" + t["body"])
        for m in methods if kind != "connection" else [role["apply_method"]]:
            r = dict(role, apply_method=m, apply_value={"link": role["apply_value"] if role["apply_method"] == "link" else "https://hireloop.example/jobs/demo",
                                                        "email": "careers@hireloop.example", "linkedin_cv": None}[m])
            for h in hooks or [""]:
                text = tpl.fill(t["body"], tpl.variables(r, cand, h, cfg))
                if not tpl.message_problems(text, kind, r, cand, cfg):
                    break
            print(f"--- rendered for {cand['name']} [{m}] ({len(text)} chars):\n{text}")


def cmd_approve(args):
    cfg, conn, clock, *_ = context(args)
    edits = {}
    for e in args.edit or []:
        kind, path = e.split("=", 1)
        edits[kind] = Path(path).read_text().strip()
    if not args.yes:
        cmd_templates(args)
        if input("\nApprove these three templates for this role? [y/N] ").strip().lower() != "y":
            print("Not approved. Edit with --edit connection=path.txt and run again.")
            return
    probs = tpl.approve(conn, args.role_id, args.by, clock.now(), edits)
    print("Approved. The agent now runs this role on its own." if not probs else "Not approved:\n- " + "\n- ".join(probs))


def write_ranked(role, ranked, path: Path, initials: bool, floor: int = 60) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    def nm(n):
        return " ".join(p[0] + "." for p in n.split()) if initials else n

    def cell(x):
        return str(x or "").replace("|", "/")
    lines = [f"# Ranked candidates: {role['title']} ({role['id']})", "",
             f"{len(ranked)} profiles scored. Must-haves are worth 60 points (unknown counts half), nice-to-haves 30, "
             f"a target company or industry 10, and a failed must-have caps the score at 40. "
             f"Only candidates scoring {floor} or more are contacted, best first, up to the role's target.", "",
             "| # | Candidate | Headline | Score | Contact? | From | Reason |", "|---|---|---|---|---|---|---|"]
    for i, s in enumerate(ranked, 1):
        lines.append(f"| {i} | {nm(s['name'])} | {cell(s['headline'])} | {s['score']} | "
                     f"{'yes' if s['score'] >= floor else 'no'} | {'talent pool' if s.get('source') == 'pool' else 'LinkedIn'} | "
                     f"{cell(s['reason'])} |")
    path.write_text("\n".join(lines) + "\n")


def cmd_source(args):
    cfg, conn, clock, adapter, guard, llm, agent = context(args)
    role = load_role(conn, args.role_id)
    ranked = agent.source(role)
    print("\n".join(agent.events))
    out = Path(args.out) if args.out else Path(cfg["storage"]["export_dir"]) / f"ranked_{role['id']}.md"
    write_ranked(role, ranked, out, args.initials, cfg['workflow']['min_score_to_contact'])
    for i, s in enumerate(ranked, 1):
        print(f"{i:>2}. {s['score']:>3}  {s['name']:<20} {s['reason']}")
    print(f"\nRanked list written to {out}")


def cmd_run(args):
    *_, agent = context(args)
    for e in agent.run_once():
        print(e)


def cmd_simulate(args):
    """Run the daily loop on a fake clock: every `step` hours for `days` days."""
    if args.fresh:
        cfg = load_config(args.config)
        for p in (cfg["storage"]["db_path"], cfg["storage"]["mock_state_path"]):
            Path(p).unlink(missing_ok=True)
    start = datetime.fromisoformat(args.start).replace(tzinfo=CAIRO)
    clock = Clock(start)
    cfg, conn, clock, adapter, guard, llm, agent = context(args, clock)
    cfg["pacing"]["scale"] = 0      # no real sleeping in a simulation
    if args.fresh:
        for f in args.roles:
            role = load_role_file(f)
            save_role(conn, role, intake(role, llm), clock.now())
            r = load_role(conn, role["id"])
            tpl.save_drafts(conn, role["id"], tpl.draft(r, llm, cfg))
            tpl.approve(conn, role["id"], "demo (auto-approved)", clock.now())
    end = start + timedelta(days=args.days)
    while clock.now() < end:
        for e in agent.run_once():
            print(e)
        clock.advance(hours=args.step)
    print()
    cmd_status(args, conn)


def cmd_status(args, conn=None):
    if conn is None:
        _, conn, *_ = context(args)
    roles = conn.execute("SELECT id, title, status, target_count FROM roles").fetchall()
    for r in roles:
        counts = dict(conn.execute("SELECT status, COUNT(*) FROM role_candidates WHERE role_id=? GROUP BY status",
                                   (r["id"],)).fetchall())
        print(f"{r['id']} [{r['status']}] target {r['target_count']}: " +
              ", ".join(f"{s} {counts[s]}" for s in STATUS_ORDER if counts.get(s)))
    flags = conn.execute("SELECT rc.role_id, c.name, rc.human_note FROM role_candidates rc JOIN candidates c "
                         "ON c.id=rc.candidate_id WHERE rc.needs_human=1").fetchall()
    if flags:
        print("\nNeeds a human:")
        for f in flags:
            print(f"- [{f['role_id']}] {f['name']}: {f['human_note']}")


def cmd_set_status(args):
    _, conn, *_ = context(args)
    conn.execute("UPDATE roles SET status=? WHERE id=?", (args.status, args.role_id))
    conn.commit()
    print(f"{args.role_id} is now {args.status}.")


def cmd_kill(args):
    _, conn, *_ = context(args)
    set_setting(conn, "kill_switch", args.state == "on")
    if args.state == "off":
        cfg = load_config(args.config)
        set_setting(conn, f"paused:{cfg['linkedin']['account_id']}", None)
    print(f"Kill switch {args.state}.")


def cmd_export(args):
    from .sheets import export
    cfg, conn, *_ = context(args)
    for line in export(cfg, conn):
        print(line)


def cmd_schedule(args):
    from apscheduler.schedulers.blocking import BlockingScheduler
    cfg, conn, clock, adapter, guard, llm, agent = context(args)
    sched = BlockingScheduler(timezone=CAIRO)

    def tick():
        for e in agent.run_once():
            print(e, flush=True)
        if cfg["sheets"]["enabled"]:
            from .sheets import export
            export(cfg, conn)
    days = ",".join(cfg["pacing"]["active_days"])
    h0, h1 = int(cfg["pacing"]["active_start"][:2]), int(cfg["pacing"]["active_end"][:2])
    sched.add_job(tick, "cron", day_of_week=days, hour=f"{h0}-{h1 - 1}", minute="7", jitter=600)
    print(f"Scheduled hourly runs {cfg['pacing']['active_start']}-{cfg['pacing']['active_end']} Cairo on {days}. Ctrl+C to stop.")
    tick()
    sched.start()


def cmd_webhook(args):
    from .adapters.unipile import serve_webhooks
    cfg, conn, *_ = context(args)
    serve_webhooks(conn, args.port)


def cmd_receipt(args):
    """Show every message sent to one person, with where each part came from and the checks it passed."""
    from .receipts import render
    _, conn, *_ = context(args)
    rows = conn.execute(
        "SELECT m.kind, m.text, m.sources_json, m.sent_at, c.name FROM messages m "
        "JOIN role_candidates rc ON rc.id=m.role_candidate_id JOIN candidates c ON c.id=rc.candidate_id "
        "WHERE rc.role_id=? AND (c.linkedin_id=? OR lower(c.name)=lower(?)) AND m.direction='out' ORDER BY m.id",
        (args.role_id, args.person, args.person)).fetchall()
    if not rows:
        print(f"No messages sent to '{args.person}' for {args.role_id}.")
    for r in rows:
        print(f"\n===== {r['kind']} to {r['name']} at {r['sent_at'][:16]}\n{r['text']}\n")
        print(render(json.loads(r["sources_json"])) if r["sources_json"] else "(no receipt)")


def cmd_mark_applied(args):
    """Email method: the team marks people whose CV arrived by email (no inbox integration in the prototype)."""
    _, conn, clock, *_ = context(args)
    row = conn.execute("SELECT rc.id, rc.status, c.name FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
                       "WHERE rc.role_id=? AND (c.linkedin_id=? OR lower(c.name)=lower(?))",
                       (args.role_id, args.person, args.person)).fetchone()
    if not row:
        print(f"No candidate '{args.person}' for {args.role_id}.")
        return
    if row["status"] in ("not_interested", "applied"):
        print(f"{row['name']} is already {row['status']}.")
        return
    conn.execute("UPDATE role_candidates SET status='applied', closed_at=?, cv_ref=? WHERE id=?",
                 (clock.now().isoformat(), args.note or "CV received by email", row["id"]))
    conn.commit()
    print(f"{row['name']} marked applied for {args.role_id}.")


def cmd_pool(args):
    """HireLoop's talent pool: how many screened profiles are kept, and optional clean-up."""
    from . import pool
    cfg, conn, clock, *_ = context(args)
    if args.prune:
        print(f"Deleted {pool.prune(conn, cfg, clock.now())} profiles older than the retention period.")
    for k, v in pool.stats(conn, cfg, clock.now()).items():
        print(f"{k.replace('_', ' '):<18} {v}")


def cmd_forget(args):
    """Right to be forgotten: delete a person everywhere and never add them again."""
    from . import pool
    _, conn, clock, *_ = context(args)
    name = pool.forget(conn, args.person, clock.now())
    print(f"{name} deleted and blocked for good." if name else
          f"No stored profile for '{args.person}'." + ("" if " " in args.person.strip() else
                                                     " The LinkedIn id is blocked anyway."))


def cmd_reset(args):
    cfg = load_config(args.config)
    d = Path(cfg["storage"]["db_path"]).parent
    if d.exists() and d.name == "data":
        shutil.rmtree(d)
    print("Local data deleted.")


def main(argv=None):
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="app.cli", description="HireLoop AI recruiter agent")
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--offline", action="store_true", help="never call the AI; use the rule fallbacks")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("intake", help="step 1-2: build the search profile and draft templates")
    s.add_argument("role_file"); s.set_defaults(fn=cmd_intake)
    s = sub.add_parser("templates", help="show templates rendered for every application method")
    s.add_argument("role_id"); s.add_argument("--method", choices=["link", "email", "linkedin_cv"]); s.set_defaults(fn=cmd_templates)
    s = sub.add_parser("approve", help="the one human step: approve the three templates for a role")
    s.add_argument("role_id"); s.add_argument("--by", default="team member"); s.add_argument("--yes", action="store_true")
    s.add_argument("--method"); s.add_argument("--edit", action="append", help="kind=path.txt to replace a template")
    s.set_defaults(fn=cmd_approve)
    s = sub.add_parser("source", help="steps 3-4 only: search, score, rank (no outreach)")
    s.add_argument("role_id"); s.add_argument("--out"); s.add_argument("--initials", action="store_true")
    s.set_defaults(fn=cmd_source)
    s = sub.add_parser("run", help="do everything that is due now, within the caps"); s.set_defaults(fn=cmd_run)
    s = sub.add_parser("simulate", help="run the daily loop on a fake clock against the mock LinkedIn")
    s.add_argument("--days", type=int, default=10); s.add_argument("--step", type=int, default=3)
    s.add_argument("--start", default="2026-12-20T09:00"); s.add_argument("--fresh", action="store_true")
    s.add_argument("--roles", nargs="*", default=[str(ROOT / "roles/senior_accountant.yaml"),
                                                  str(ROOT / "roles/financial_analyst.yaml")])
    s.set_defaults(fn=cmd_simulate)
    s = sub.add_parser("status", help="statuses per role and anything flagged for a human"); s.set_defaults(fn=cmd_status)
    s = sub.add_parser("set-status", help="open / on_hold / filled")
    s.add_argument("role_id"); s.add_argument("status", choices=["open", "on_hold", "filled"]); s.set_defaults(fn=cmd_set_status)
    s = sub.add_parser("kill", help="kill switch: stop or allow all sending")
    s.add_argument("state", choices=["on", "off"]); s.set_defaults(fn=cmd_kill)
    s = sub.add_parser("export", help="write the tracking sheet (CSV, and Google Sheets if enabled)"); s.set_defaults(fn=cmd_export)
    s = sub.add_parser("schedule", help="run hourly in working hours, forever"); s.set_defaults(fn=cmd_schedule)
    s = sub.add_parser("webhook", help="receive Unipile webhooks"); s.add_argument("--port", type=int, default=8787)
    s.set_defaults(fn=cmd_webhook)
    s = sub.add_parser("receipt", help="where every part of the messages sent to a person came from")
    s.add_argument("role_id"); s.add_argument("person", help="LinkedIn id or full name"); s.set_defaults(fn=cmd_receipt)
    s = sub.add_parser("mark-applied", help="mark someone applied (CV received by email)")
    s.add_argument("role_id"); s.add_argument("person", help="LinkedIn id or full name"); s.add_argument("--note")
    s.set_defaults(fn=cmd_mark_applied)
    s = sub.add_parser("pool", help="talent pool size and retention; --prune deletes expired profiles")
    s.add_argument("--prune", action="store_true"); s.set_defaults(fn=cmd_pool)
    s = sub.add_parser("forget", help="delete a person everywhere and never contact them again")
    s.add_argument("person", help="LinkedIn id or full name"); s.set_defaults(fn=cmd_forget)
    s = sub.add_parser("reset", help="delete all local data"); s.set_defaults(fn=cmd_reset)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
