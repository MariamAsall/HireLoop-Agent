"""Team dashboard: `uv run streamlit run dashboard.py`.

Four pages in the sidebar:
- Home: what needs the team, the headline numbers, one card per role and how far candidates got.
- Candidates: everyone the agent found, with one plain status and the reason they were picked.
- Conversations: each chat, with a receipt for every message the agent sent.
- Roles & messages: role status, template approval and "mark applied" for the email method.
The sidebar also holds the agent's state, the stop-all-sending switch (kill switch) and today's limits.

This file only reads and shows data. Every write goes through the same calls as before.
"""
import html
import json
import sys
from datetime import datetime
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from app import pool
from app import templates as tpl
from app.clock import CAIRO, Clock
from app.config import load_config
from app.db import connect, get_setting, set_setting
from app.guard import Guard
from app.intake import load_role
from app.sheets import QUERY

st.set_page_config(page_title="Native · Recruiter", page_icon=":material/work:", layout="wide",
                   initial_sidebar_state="auto")
cfg = load_config()


# ---------- demo data for the hosted demo ----------
# Streamlit Community Cloud starts with an empty disk (data/ is not in git). There, and only with the mock
# LinkedIn, the README's offline demo is run once so the dashboard has something to show.
DEMO_STEPS = [
    ["reset"],
    ["--offline", "simulate", "--fresh", "--days", "12"],
    ["--offline", "intake", "roles/pharos_senior_accountant.yaml"],
    ["--offline", "approve", "pharos-senior-accountant", "--yes", "--by", "Mariam"],
    ["--offline", "simulate", "--days", "10", "--start", "2027-01-17T09:00"],
]


def has_roles() -> bool:
    db = Path(cfg["storage"]["db_path"])
    if not db.exists():
        return False
    c = connect(str(db))
    try:
        return c.execute("SELECT COUNT(*) FROM roles").fetchone()[0] > 0
    except Exception:
        return False
    finally:
        c.close()


def load_demo() -> None:
    """Run the README's offline demo in this process, once at a time.

    A file lock keeps two visitors (or two server processes) from building the demo at the same time; whoever gets
    the lock second finds the roles already there and does nothing. Output goes to the logs, not the page.
    """
    import contextlib
    import fcntl
    import io
    import traceback

    from app import cli

    lock_path = Path(cfg["storage"]["db_path"]).parent.parent / ".demo.lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            if has_roles():
                return
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                try:
                    for step in DEMO_STEPS:
                        cli.main(step)
                except BaseException:
                    traceback.print_exc()
                    print(out.getvalue(), file=sys.__stderr__)
                    raise
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


@st.cache_resource(show_spinner=False)
def demo_ready() -> bool:
    """Build the demo once per server process; every session after that reuses the result."""
    load_demo()
    return True


on_cloud = Path(__file__).resolve().parts[1:3] == ("mount", "src")
if on_cloud and cfg["linkedin"]["adapter"] == "mock" and not has_roles():
    with st.spinner("Preparing the demo data…"):
        try:
            demo_ready()
        except BaseException:
            demo_ready.clear()
            st.error("The demo data could not be prepared. Please refresh the page in a minute.")
            st.stop()

conn = connect(cfg["storage"]["db_path"])
account = cfg["linkedin"]["account_id"]
guard = Guard(cfg, conn, Clock(), set(), cfg["linkedin"]["adapter"] == "mock")

# ---------- look (tokens from the Native design spec) ----------
NAVY, NAVY_INK, NAVY_DEEP = "#0A335B", "#26385B", "#0F1429"
TEAL, TEAL_STRONG, TEAL_TEXT = "#5FA9C0", "#2F7A91", "#1F6F86"
AMBER, AMBER_BRIGHT = "#FBB400", "#FFB608"
SURFACE, PAGE, MUTED, LINE = "#F4F4F4", "#F9F9FB", "#757576", "#DEE2E6"

# status -> plain label, group, text colour, background
STATUS = {
    "found": ("Shortlisted", "progress", NAVY, "#E7EEF5"),
    "invited": ("Invite sent", "progress", NAVY, "#E7EEF5"),
    "connected": ("Connected", "progress", NAVY, "#E7EEF5"),
    "messaged": ("Job message sent", "progress", NAVY, "#E7EEF5"),
    "followed_up": ("Follow-up sent", "progress", NAVY, "#E7EEF5"),
    "replied": ("Replied", "replied", NAVY, "#FFE9B0"),
    "applied": ("Applied", "applied", "#FFFFFF", TEAL_STRONG),
    "not_interested": ("Not interested", "closed", "#5B5B5C", "#ECECEC"),
    "no_response": ("No reply", "closed", "#5B5B5C", "#ECECEC"),
    "withdrawn": ("Invite withdrawn", "closed", "#5B5B5C", "#ECECEC"),
    "skipped": ("Not a match", "closed", "#5B5B5C", "#ECECEC"),
}
GROUPS = {"progress": "In progress", "replied": "Replied", "applied": "Applied", "closed": "Closed"}
ROLE_STATUS = {"open": "Open", "on_hold": "On hold", "filled": "Filled"}
METHOD = {"link": "Apply with a Native link", "email": "Send a CV by email", "linkedin_cv": "Send a CV in the LinkedIn chat"}
KIND = {"connection": "Connection note", "job": "Job message", "follow_up": "Follow-up", "answer": "Answer",
        "reply": "Reply"}
CARD_COLOURS = [(NAVY, "#FFFFFF", "rgba(255,255,255,.78)", "rgba(255,255,255,.22)", AMBER),
                (TEAL_STRONG, "#FFFFFF", "rgba(255,255,255,.85)", "rgba(255,255,255,.25)", AMBER),
                (AMBER, NAVY, "rgba(10,51,91,.78)", "rgba(10,51,91,.16)", NAVY)]



def svg_url(svg: str) -> str:
    """An inline SVG as a CSS url(); st.html drops <svg> tags, CSS backgrounds are kept."""
    from urllib.parse import quote
    return "url(\"data:image/svg+xml;utf8," + quote(svg) + "\")"


WAVE = svg_url("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1440 90' preserveAspectRatio='none'>"
               "<path d='M0,38 C240,96 480,98 720,58 C960,18 1200,8 1440,46 L1440,90 L0,90 Z' fill='" + PAGE + "'/></svg>")
DOODLE = svg_url(
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 260 150' fill='none' stroke='#fff' stroke-width='2.2' "
    "stroke-linecap='round' stroke-linejoin='round'>"
    "<path d='M8 128c26-6 40-30 64-30 22 0 18 26 40 26 26 0 30-46 58-58 18-8 34-4 48-14' stroke-dasharray='5 7' "
    "opacity='.7'/><path d='M206 36l46-20-18 46-10-16z'/><path d='M224 46l28-30'/>"
    "<circle cx='40' cy='40' r='14' stroke='" + TEAL + "'/><path d='M33 40l5 5 9-10' stroke='" + TEAL + "'/>"
    "<path d='M118 26l4 9 10 1-7 7 2 10-9-5-9 5 2-10-7-7 10-1z' stroke='" + AMBER + "'/></svg>")

st.html(f"""<style>
.block-container {{padding-top: 1.6rem; padding-bottom: 4rem; max-width: 1180px;}}
h1, h2, h3, h4 {{color: {NAVY};}}
[data-testid="stHeader"] {{background: transparent;}}

/* sidebar */
[data-testid="stSidebar"] .brand {{font-weight: 700; font-size: 1.35rem; color: #fff; letter-spacing: -.01em;
  margin: 4px 0 0 0;}}
[data-testid="stSidebar"] .brand span {{color: {AMBER_BRIGHT};}}
[data-testid="stSidebar"] .brand-sub {{color: rgba(255,255,255,.7); font-size: .82rem; margin-bottom: 6px;}}
[data-testid="stSidebar"] [data-testid="stPageLink"] a span {{font-weight: 600; font-size: .95rem; color: #fff;}}
[data-testid="stSidebar"] [data-testid="stPageLink"] a {{padding: 8px 12px; border-radius: 10px;}}
[data-testid="stSidebar"] [data-testid="stPageLink"] a:hover {{background: rgba(255,255,255,.08);}}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"][aria-current="page"],
[data-testid="stSidebar"] [data-testid="stPageLink"] a[aria-current="page"] {{background: rgba(251,180,0,.16);}}
[data-testid="stSidebar"] .brand-wrap {{margin: -1.2rem 0 18px 0;}}
.agent-state {{border-radius: 14px; padding: 12px 14px; margin: 6px 0 10px 0; background: rgba(255,255,255,.08);}}
.agent-state .dot {{display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 8px;}}
.agent-state b {{color: #fff; font-size: .95rem;}}
.agent-state p {{color: rgba(255,255,255,.75); font-size: .8rem; margin: 4px 0 0 0; line-height: 1.4;}}

/* hero */
.hero {{position: relative; background: {NAVY}; border-radius: 24px 24px 0 0; padding: 34px 40px 70px 40px;
  overflow: hidden; margin-bottom: 8px;}}
.hero h1 {{color: #fff; font-size: 2.6rem; font-weight: 600; line-height: 1.08; margin: 0; padding: 0;}}
.hero h1 .t {{color: {TEAL};}} .hero h1 .a {{color: {AMBER_BRIGHT};}}
.hero .lead {{color: rgba(255,255,255,.88); font-size: 1rem; max-width: 560px; margin: 14px 0 0 0; line-height: 1.55;}}
.hero .lead b {{color: #fff;}}
.hero .doodle {{position: absolute; right: 40px; top: 34px; width: 260px; height: 150px; background: {DOODLE} no-repeat center / contain;}}
@media (max-width: 760px) {{ .hero {{padding: 26px 22px 64px 22px;}} .hero h1 {{font-size: 2rem;}} .hero .doodle {{display: none;}} }}
.hero .wave {{position: absolute; left: 0; bottom: -1px; width: 100%; height: 56px; background: {WAVE} no-repeat center / 100% 100%;}}
.ribbon {{display: inline-flex; align-items: center; margin-top: 18px;}}
.ribbon .stub {{width: 14px; height: 40px; background: {TEAL}; border-radius: 4px 0 0 4px;}}
.ribbon .flag {{height: 40px; display: flex; align-items: center; padding: 0 44px 0 14px; background: {AMBER};
  color: {NAVY}; font-weight: 700; font-size: 1rem;
  clip-path: polygon(0 0, 100% 0, calc(100% - 16px) 50%, 100% 100%, 0 100%);}}

/* sections */
.section {{color: {NAVY}; font-size: 1.45rem; font-weight: 700; margin: 30px 0 4px 0;}}
.section-sub {{color: {MUTED}; font-size: .92rem; margin: 0 0 14px 0;}}
.page-title {{color: {NAVY}; font-size: 2rem; font-weight: 700; margin: 0;}}
.page-sub {{color: {MUTED}; font-size: .98rem; margin: 4px 0 22px 0; max-width: 720px; line-height: 1.5;}}

/* numbers */
.num {{background: #fff; border: 1px solid {LINE}; border-radius: 18px; padding: 18px 20px; height: 100%;}}
.num .v {{color: {NAVY}; font-size: 2.1rem; font-weight: 700; line-height: 1.1;}}
.num .l {{color: {NAVY}; font-size: .95rem; font-weight: 600; margin-top: 2px;}}
.num .s {{color: {MUTED}; font-size: .8rem; margin-top: 2px;}}

/* role cards: navy, teal, amber */
.rc {{border-radius: 24px; padding: 22px 22px 20px 22px; height: 100%;}}
.rc .top {{display: flex; justify-content: space-between; align-items: flex-start; gap: 8px;}}
.rc h3 {{font-size: 1.25rem; font-weight: 700; margin: 0; padding: 0; line-height: 1.25;}}
.rc .client {{font-size: .85rem; margin-top: 4px;}}
.rc .tag {{font-size: .72rem; font-weight: 700; border-radius: 999px; padding: 3px 10px; white-space: nowrap;}}
.rc .prog {{font-size: .85rem; margin: 18px 0 6px 0;}}
.rc .track {{height: 8px; border-radius: 999px; overflow: hidden;}}
.rc .track > div {{height: 8px; border-radius: 999px;}}
.rc .row {{display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-top: 18px;}}
.rc .row div {{font-size: .78rem;}}
.rc .row b {{display: block; font-size: 1.35rem; font-weight: 700; line-height: 1.2;}}
.rc .how {{font-size: .8rem; margin-top: 16px; padding-top: 12px;}}

/* attention */
.todo {{background: #fff; border: 1px solid {LINE}; border-left: 6px solid {AMBER}; border-radius: 16px;
  padding: 16px 20px;}}
.todo .who {{color: {NAVY}; font-weight: 700; font-size: 1.05rem;}}
.todo .role {{color: {MUTED}; font-size: .85rem; font-weight: 500;}}
.todo .why {{color: {NAVY_INK}; font-size: .95rem; margin-top: 6px;}}
.todo .said {{color: {NAVY_INK}; background: {SURFACE}; border-radius: 12px; padding: 10px 14px; margin-top: 10px;
  font-size: .9rem;}}
.allclear {{background: #fff; border: 1px solid {LINE}; border-radius: 16px; padding: 16px 20px; color: {NAVY};}}
.allclear b {{color: {TEAL_TEXT};}}

/* pills */
.pill {{display: inline-block; padding: 3px 11px; border-radius: 999px; font-size: .76rem; font-weight: 600;
  white-space: nowrap;}}

/* chat */
.msg {{display: flex; margin: 10px 0;}}
.msg.out {{justify-content: flex-end;}}
.bubble {{max-width: 72%; border-radius: 18px; padding: 12px 16px; font-size: .93rem; line-height: 1.5;}}
.msg.out .bubble {{background: {NAVY}; color: #fff; border-bottom-right-radius: 6px;}}
.msg.in .bubble {{background: #fff; color: {NAVY_INK}; border: 1px solid {LINE}; border-bottom-left-radius: 6px;}}
.bubble .meta {{font-size: .72rem; opacity: .75; margin-bottom: 4px; font-weight: 600;}}
.person {{background: #fff; border: 1px solid {LINE}; border-radius: 18px; padding: 16px 20px; margin-bottom: 6px;}}
.person .n {{color: {NAVY}; font-weight: 700; font-size: 1.1rem;}}
.person .h {{color: {MUTED}; font-size: .88rem; margin-top: 2px;}}

.foot {{color: {MUTED}; font-size: .8rem; margin-top: 26px; border-top: 1px solid {LINE}; padding-top: 12px;}}
.steps {{color: {NAVY_INK}; font-size: .9rem; line-height: 1.5; margin: 10px 0 6px 0;}}
.steps > div {{display: flex; align-items: flex-start; margin-bottom: 8px;}}
.step {{flex: none; display: inline-flex; align-items: center; justify-content: center; width: 24px; height: 24px;
  border-radius: 50%; background: {AMBER}; color: {NAVY}; font-weight: 700; font-size: .8rem; margin-right: 8px;}}
</style>""")


def pill(status: str) -> str:
    label, _, fg, bg = STATUS.get(status, (status, "", NAVY, SURFACE))
    return f"<span class='pill' style='color:{fg};background:{bg}'>{label}</span>"


def label(status: str) -> str:
    return STATUS.get(status, (status,))[0]


def pct(a: int, b: int) -> str:
    return f"{a / b:.0%}" if b else "–"


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def page_head(title: str, sub: str) -> None:
    st.html(f"<div class='page-title'>{title}</div><div class='page-sub'>{sub}</div>")


# ---------- data ----------
roles = conn.execute("SELECT id, title, status, target_count FROM roles ORDER BY created_at").fetchall()
role_info = {r["id"]: load_role(conn, r["id"]) for r in roles}


def client_of(rid: str) -> str:
    role = role_info[rid]
    return role["client_name"] + ("" if role["client_visible"] else " (confidential)")


def role_label(rid: str) -> str:
    title = next(r["title"] for r in roles if r["id"] == rid)
    return f"{title} · {role_info[rid]['client_name']}"


def counts(frame: pd.DataFrame) -> dict:
    return {"found": len(frame), "invited": int(frame["invited_at"].notna().sum()),
            "accepted": int((frame["invited_at"].notna() & frame["connected_at"].notna()).sum()),
            "connected": int(frame["connected_at"].notna().sum()), "messaged": int(frame["messaged_at"].notna().sum()),
            "replied": int(frame["replied_at"].notna().sum()), "applied": int((frame["status"] == "applied").sum()),
            "contacted": int((~frame["status"].isin(["found", "skipped"])).sum())}


if roles:
    df_all = pd.read_sql_query(QUERY.replace("SELECT rc.role_id,", "SELECT rc.role_id, rc.source,"), conn)
else:
    df_all = pd.DataFrame()
flags = df_all[df_all["needs_human"] == 1] if len(df_all) else df_all

# ---------- sidebar: brand, agent state, stop switch, limits ----------
with st.sidebar:
    st.html("<div class='brand-wrap'><div class='brand'>native<span>.</span> recruiter</div>"
            "<div class='brand-sub'>LinkedIn outreach, handled for you</div></div>")


def sidebar_state() -> None:
    kill_now = bool(get_setting(conn, "kill_switch", False))
    paused = get_setting(conn, f"paused:{account}")
    slow = get_setting(conn, f"slow:{account}")
    p = cfg["pacing"]
    if kill_now:
        dot, head, sub = "#F87171", "Sending is stopped", "Nothing will be sent until you turn sending back on."
    elif paused:
        dot, head, sub = AMBER, "Paused for safety", "The agent paused itself. See the note below."
    elif slow:
        dot, head, sub = AMBER, "Running slowly", "Fewer invites were accepted, so the agent halved its daily limits."
    elif guard.in_active_hours():
        dot, head, sub = "#4ADE80", "Working now", "The agent is contacting candidates."
    else:
        dot, head, sub = TEAL, "Resting", f"It works Sunday to Thursday, {p['active_start']}–{p['active_end']} Cairo time."
    st.html(f"<div class='agent-state'><span class='dot' style='background:{dot}'></span><b>{head}</b>"
            f"<p>{sub}</p></div>")
    allow = st.toggle("Allow sending", value=not kill_now,
                      help="Turn this off to stop every invite and message straight away (the kill switch).")
    if allow == kill_now:
        set_setting(conn, "kill_switch", not allow)
        st.rerun()
    if paused:
        st.error(f"Paused: {paused}")
        if st.button("Clear the pause", width="stretch"):
            set_setting(conn, f"paused:{account}", None)
            st.rerun()
    if slow:
        st.warning(f"Limits halved: {slow}")

    last_day = conn.execute("SELECT MAX(day) FROM action_log WHERE ok=1").fetchone()[0]
    with st.expander("Daily limits"):
        st.caption(f"Use on the last working day ({last_day or 'none yet'}). The limits keep the LinkedIn "
                   f"account safe.")
        for action, name in (("invite", "Invites"), ("message", "Messages"), ("profile_view", "Profile views")):
            used = guard.used(action, last_day) if last_day else 0
            cap = max(1, guard.cap(action))
            st.progress(min(1.0, used / cap), text=f"{name}: {used} of {cap}")
        st.caption(f"It waits {p['min_gap_seconds']}–{p['max_gap_seconds']} seconds between actions.")
        st.caption(f"Technical: LinkedIn {cfg['linkedin']['adapter']} · dry run {cfg['linkedin']['dry_run']} · "
                   f"allowlist {cfg['linkedin']['allowlist_mode']}")


# ---------- home ----------
def home() -> None:
    tot = counts(df_all)
    open_roles = sum(r["status"] == "open" for r in roles)
    doodle = "<div class='doodle' aria-hidden='true'></div>"
    need = len(flags)
    lead = ("Here's where your hiring stands. The agent finds people on LinkedIn, invites them and sends the job. "
            "<b>You only approve the messages once per role.</b>")
    st.html(f"<div class='hero'>{doodle}<h1><span class='t'>Your hiring,</span> <span class='a'>at a glance.</span>"
            f"</h1><div class='lead'>{lead}</div>"
            f"<div class='ribbon'><span class='stub'></span><span class='flag'>"
            f"{need} {'reply needs' if need == 1 else 'replies need'} you · {open_roles} open "
            f"{'role' if open_roles == 1 else 'roles'}</span></div><div class='wave'></div></div>")

    # 1. what needs the team
    st.html("<div class='section'>Needs your attention</div><div class='section-sub'>Candidates asked something the "
            "agent shouldn't answer alone. Reply to them on LinkedIn, then mark it as handled.</div>")
    if not need:
        st.html("<div class='allclear'><b>All clear.</b> Nothing is waiting for the team right now.</div>")
    for _, f in flags.iterrows():
        said = conn.execute(
            "SELECT m.text FROM messages m JOIN role_candidates rc ON rc.id=m.role_candidate_id "
            "JOIN candidates c ON c.id=rc.candidate_id WHERE rc.role_id=? AND c.name=? AND m.direction='in' "
            "ORDER BY m.id DESC LIMIT 1", (f["role_id"], f["candidate"])).fetchone()
        x, y = st.columns([5, 1], vertical_alignment="center")
        x.html(f"<div class='todo'><div class='who'>{esc(f['candidate'])} "
               f"<span class='role'>· {esc(role_label(f['role_id']))}</span></div>"
               f"<div class='why'>{esc(f['human_note'][:1].upper() + f['human_note'][1:])}</div>"
               + (f"<div class='said'>“{esc(said[0])}”</div>" if said else "") + "</div>")
        if y.button("Mark as handled", key=f"done{f['role_id']}{f['candidate']}", width="stretch", type="primary"):
            conn.execute("UPDATE role_candidates SET needs_human=0 WHERE role_id=? AND candidate_id="
                         "(SELECT id FROM candidates WHERE name=?)", (f["role_id"], f["candidate"]))
            conn.commit()
            st.rerun()

    # 2. the numbers that matter
    st.html("<div class='section'>So far</div><div class='section-sub'>Across all roles.</div>")
    nums = [(tot["contacted"], "People contacted", f"out of {tot['found']} shortlisted"),
            (tot["replied"], "Replied", f"{pct(tot['replied'], tot['messaged'])} of those who got the job"),
            (tot["applied"], "Applied", "applied or sent a CV"),
            (open_roles, "Open roles", f"{len(roles)} roles in total")]
    for col, (v, lab, sub) in zip(st.columns(4), nums):
        col.html(f"<div class='num'><div class='v'>{v}</div><div class='l'>{lab}</div><div class='s'>{sub}</div></div>")

    # 3. one card per role
    st.html("<div class='section'>Your roles</div><div class='section-sub'>How far each role has got towards its "
            "target.</div>")
    per_row = 3
    for start in range(0, len(roles), per_row):
        cols = st.columns(per_row)
        for i, r in enumerate(roles[start:start + per_row]):
            role = role_info[r["id"]]
            c = counts(df_all[df_all["role_id"] == r["id"]])
            done = min(100, round(100 * c["contacted"] / max(1, r["target_count"])))
            bg, fg, soft, track, bar = CARD_COLOURS[(start + i) % 3]
            approved = tpl.approved(conn, r["id"])
            tag_bg, tag_fg = ("rgba(255,255,255,.95)", NAVY) if fg == "#FFFFFF" else (NAVY, "#fff")
            tag = ROLE_STATUS.get(r["status"], r["status"]) if approved else "Messages to approve"
            cols[i].html(
                f"<div class='rc' style='background:{bg};color:{fg}'>"
                f"<div class='top'><h3 style='color:{fg}'>{esc(r['title'])}</h3>"
                f"<span class='tag' style='background:{tag_bg};color:{tag_fg}'>{tag}</span></div>"
                f"<div class='client' style='color:{soft}'>{esc(client_of(r['id']))}</div>"
                f"<div class='prog' style='color:{soft}'>Contacted <b style='color:{fg}'>{c['contacted']}</b> "
                f"of {r['target_count']}</div>"
                f"<div class='track' style='background:{track}'><div style='width:{done}%;background:{bar}'></div></div>"
                f"<div class='row'><div style='color:{soft}'><b style='color:{fg}'>{c['invited']}</b>invited</div>"
                f"<div style='color:{soft}'><b style='color:{fg}'>{pct(c['accepted'], c['invited'])}</b>accepted</div>"
                f"<div style='color:{soft}'><b style='color:{fg}'>{c['replied']}</b>replied</div>"
                f"<div style='color:{soft}'><b style='color:{fg}'>{c['applied']}</b>applied</div></div>"
                f"<div class='how' style='color:{soft};border-top:1px solid {track}'>{METHOD[role['apply_method']]}"
                f" · {'Arabic' if role['language'] == 'ar' else 'English'}</div></div>")

    # 4. how far candidates got
    st.html("<div class='section'>How candidates are moving</div><div class='section-sub'>Each step keeps the people "
            "who made it that far.</div>")
    with st.container(border=True):
        stages = ["Shortlisted", "Connected", "Got the job", "Replied", "Applied"]
        vals = [tot["found"], tot["connected"], tot["messaged"], tot["replied"], tot["applied"]]
        fdf = pd.DataFrame({"stage": stages, "people": vals, "colour": [NAVY, NAVY, NAVY, TEAL, AMBER]})
        bars = alt.Chart(fdf).mark_bar(cornerRadiusEnd=8, height=28).encode(
            x=alt.X("people:Q", title=None, axis=None, scale=alt.Scale(domain=[0, max(vals + [1]) * 1.08])),
            y=alt.Y("stage:N", sort=stages, title=None,
                    axis=alt.Axis(labelFontSize=13, labelColor=NAVY, labelFontWeight=600, ticks=False, domain=False,
                                  labelLimit=220, labelPadding=12, minExtent=150)),
            color=alt.Color("colour:N", scale=None), tooltip=["stage", "people"])
        text = bars.mark_text(align="left", dx=8, fontSize=14, fontWeight="bold").encode(
            text="people:Q", color=alt.value(NAVY))
        st.altair_chart((bars + text).properties(height=230).configure(font="Montserrat").configure_view(stroke=None),
                        width="stretch")
        st.caption(f"Connected includes people already connected from Native's talent pool, who need no invite. "
                   f"{tot['accepted']} of {tot['invited']} invites were accepted.")

    with st.expander("Daily activity: invites and messages sent each day"):
        act = pd.read_sql_query("SELECT day, action, COUNT(*) AS n FROM action_log WHERE ok=1 AND action IN "
                                "('invite','message') GROUP BY day, action ORDER BY day", conn)
        if len(act):
            act["action"] = act["action"].map({"invite": "Invites", "message": "Messages"})
            act["day"] = pd.to_datetime(act["day"]).dt.strftime("%a %d %b")
            chart = alt.Chart(act).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
                x=alt.X("day:N", title=None, sort=None, axis=alt.Axis(labelAngle=-40, labelColor=NAVY_INK)),
                y=alt.Y("n:Q", title=None, axis=alt.Axis(gridColor=LINE, labelColor=NAVY_INK)), xOffset="action:N",
                color=alt.Color("action:N", title=None, scale=alt.Scale(range=[NAVY, TEAL]),
                                legend=alt.Legend(orient="top", labelColor=NAVY_INK)),
                tooltip=["day", "action", "n"])
            st.altair_chart(chart.properties(height=260).configure(font="Montserrat").configure_view(stroke=None),
                            width="stretch")
        else:
            st.caption("No invites or messages sent yet.")

    ps = pool.stats(conn, cfg, datetime.now(CAIRO))
    st.html(f"<div class='foot'>Talent pool: {ps['in_pool']} screened profiles kept, {ps['picked_from_pool']} picks "
            f"came from the pool, {ps['forgotten']} people removed on request. Profiles are deleted "
            f"{ps['retention_days']} days after they were last read.</div>")


# ---------- candidates ----------
def candidates() -> None:
    page_head("Candidates", "Everyone the agent found, best match first, with where they are now and why they "
                            "were picked.")
    a, b = st.columns([1, 1])
    role_pick = a.selectbox("Role", ["all"] + [r["id"] for r in roles],
                            format_func=lambda x: "All roles" if x == "all" else role_label(x))
    search = b.text_input("Search", placeholder="Name, company or reason")
    view = df_all if role_pick == "all" else df_all[df_all["role_id"] == role_pick]
    grp = view["status"].map(lambda s: STATUS.get(s, ("", "closed"))[1])
    opts = ["all"] + [g for g in GROUPS if (grp == g).any()]
    pick = st.segmented_control("Show", opts, default="all", label_visibility="collapsed",
                                format_func=lambda g: f"All ({len(view)})" if g == "all"
                                else f"{GROUPS[g]} ({int((grp == g).sum())})")
    if pick and pick != "all":
        view = view[grp == pick]
    if search:
        blob = (view["candidate"].fillna("") + " " + view["headline"].fillna("") + " "
                + view["current_company"].fillna("") + " " + view["reason"].fillna("")).str.lower()
        view = view[blob.str.contains(search.lower(), regex=False)]
    more = st.toggle("Show more details (current job, company, dates)", value=False)
    show = view.assign(status=view["status"].map(label),
                       source=view["source"].map({"pool": "Native's talent pool", "search": "LinkedIn search"}),
                       invited=view["invited_at"].str[:10], replied=view["replied_at"].str[:10],
                       role=view["role_id"].map(role_label))
    cols = ["candidate", "score", "status", "reason"]
    if role_pick == "all":
        cols.insert(1, "role")
    if more:
        cols += ["headline", "current_company", "source", "invited", "replied"]
    st.dataframe(
        show[cols], hide_index=True, width="stretch", height=540,
        column_config={
            "candidate": st.column_config.TextColumn("Name", width=150),
            "role": st.column_config.TextColumn("Role", width=240),
            "headline": st.column_config.TextColumn("Current job", width="medium"),
            "current_company": "Company",
            "score": st.column_config.ProgressColumn("Match", min_value=0, max_value=100, format="%d", width=120,
                                                     help="Out of 100. People with 60 or more are contacted."),
            "status": st.column_config.TextColumn("Where they are", width=135),
            "reason": st.column_config.TextColumn("Why they were picked", width="large"),
            "source": "Found in", "invited": "Invited on", "replied": "Replied on"})
    st.caption(f"{len(view)} people. The match score is out of 100: must-haves count for 60, nice-to-haves for 30 "
               f"and working at a target company for 10. Everyone with 60 or more is contacted.")


# ---------- conversations ----------
def conversations() -> None:
    page_head("Conversations", "Every message sent and received. Each message from the agent has a receipt that "
                               "shows where each part came from.")
    msgs = pd.read_sql_query(
        "SELECT m.id, rc.role_id, c.name AS candidate, c.headline, rc.status, m.direction, m.kind, m.text, "
        "m.sources_json, m.sent_at, m.classification FROM messages m "
        "JOIN role_candidates rc ON rc.id=m.role_candidate_id JOIN candidates c ON c.id=rc.candidate_id ORDER BY m.id",
        conn)
    if not len(msgs):
        st.info("No messages yet.")
        return
    a, b = st.columns(2)
    rids = [r["id"] for r in roles if r["id"] in set(msgs["role_id"])]
    rp = a.selectbox("Role", rids, format_func=role_label)
    sub = msgs[msgs["role_id"] == rp]
    people = sub.drop_duplicates("candidate").sort_values("candidate")
    status_of = dict(zip(people["candidate"], people["status"]))
    who = b.selectbox("Candidate", list(people["candidate"]), format_func=lambda n: f"{n} · {label(status_of[n])}")
    person = people[people["candidate"] == who].iloc[0]
    st.html(f"<div class='person'><span class='n'>{esc(who)}</span> &nbsp;{pill(person['status'])}"
            f"<div class='h'>{esc(person['headline'])}</div></div>")
    for _, m in sub[sub["candidate"] == who].iterrows():
        out = m["direction"] == "out"
        meta = (f"{'Agent' if out else esc(who)} · {KIND.get(m['kind'], m['kind'] or '')} · "
                f"{m['sent_at'][:16].replace('T', ' ')}")
        if pd.notna(m["classification"]):
            meta += f" · read as {esc(m['classification']).replace('_', ' ')}"
        body = esc(m["text"]).replace("\n", "<br>")
        st.html(f"<div class='msg {'out' if out else 'in'}'><div class='bubble'><div class='meta'>{meta}</div>"
                f"{body}</div></div>")
        if out and m["sources_json"]:
            rec = json.loads(m["sources_json"])
            _, right = st.columns([1, 2.6])
            with right.expander("Receipt: where this message came from"):
                t = rec.get("template") or {}
                if t.get("approved_by"):
                    st.caption(f"Template approved by {t['approved_by']} on {t['approved_at'][:16].replace('T', ' ')}; "
                               f"{t.get('wording') or 'wording unchanged'}.")
                st.dataframe(pd.DataFrame(rec["parts"]), hide_index=True, width="stretch")
                for chk in rec["checks"]:
                    st.markdown(f":material/check_circle: **{chk['check']}**: {chk['result']}")


# ---------- roles and messages ----------
def roles_page() -> None:
    page_head("Roles & messages", "Approve the three messages for a role once, and the agent uses them for "
                                  "everyone. You can also put a role on hold here.")
    rid = st.selectbox("Role", [r["id"] for r in roles], format_func=role_label)
    r = next(x for x in roles if x["id"] == rid)
    role = role_info[rid]
    a, b = st.columns([1, 2], gap="large")
    with a:
        with st.container(border=True):
            st.markdown(f"#### {esc(r['title'])}")
            st.caption(f"{client_of(rid)}  \n{METHOD[role['apply_method']]} · "
                       f"{'Arabic' if role['language'] == 'ar' else 'English'} · target {r['target_count']} people")
            new = st.segmented_control("Role status", list(ROLE_STATUS), default=r["status"],
                                       format_func=lambda s: ROLE_STATUS[s], key=f"rs{rid}")
            if new and new != r["status"]:
                conn.execute("UPDATE roles SET status=? WHERE id=?", (new, rid))
                conn.commit()
                st.rerun()
            st.caption("Open: new candidates every working day. On hold or Filled: no new candidates.")
        if role["apply_method"] == "email":
            dfr = df_all[(df_all["role_id"] == rid) & ~df_all["status"].isin(["applied", "not_interested", "found",
                                                                                 "skipped"])]
            with st.container(border=True):
                st.markdown("#### Got a CV by email?")
                if len(dfr):
                    who = st.selectbox("From", dfr["candidate"].tolist(), key=f"ma{rid}")
                    if st.button("Mark as applied", width="stretch", key=f"mab{rid}"):
                        conn.execute("UPDATE role_candidates SET status='applied', closed_at=?, cv_ref='CV received by "
                                     "email' WHERE role_id=? AND candidate_id=(SELECT id FROM candidates WHERE name=?)",
                                     (Clock().now().isoformat(), rid, who))
                        conn.commit()
                        st.rerun()
                else:
                    st.caption("Nobody is waiting.")
    with b:
        t = tpl.load_templates(conn, rid)
        ok = tpl.approved(conn, rid)
        with st.container(border=True):
            st.markdown("#### The three messages")
            if ok:
                st.html(f"<span class='pill' style='color:#fff;background:{TEAL_STRONG}'>Approved</span>"
                        f"<div class='steps'><div>The agent is using these messages. To change one, edit it and "
                        f"press Approve again.</div></div>")
            else:
                st.html(f"<span class='pill' style='color:{NAVY};background:{AMBER}'>Waiting for your approval</span>"
                        "<div class='steps'>"
                        "<div><span class='step'>1</span><span>Read each message below.</span></div>"
                        "<div><span class='step'>2</span><span>Change the wording if you like. Keep the words in "
                        "{curly brackets}: the agent fills them in for each person.</span></div>"
                        "<div><span class='step'>3</span><span>Press Approve. The agent starts in the next working "
                        "hour.</span></div></div>")
            edits = {kk: st.text_area(KIND.get(kk, kk), v["body"], key=f"{rid}{kk}", height=140,
                                      help="{hook} is the one personal line, checked against the person's profile.")
                     for kk, v in sorted(t.items(), key=lambda kv: tpl.KINDS.index(kv[0]))}
            if st.button("Approve these messages", type="primary", key=f"ap{rid}",
                         disabled=ok and all(edits[kk] == t[kk]["body"] for kk in t)):
                probs = tpl.approve(conn, rid, "dashboard", Clock().now(), edits)
                st.error("; ".join(probs)) if probs else st.rerun()


# ---------- navigation ----------
if not roles:
    with st.sidebar:
        sidebar_state()
    page_head("Welcome", "There are no roles yet. Add one from the command line, or load the demo to look around.")
    st.code("uv run python -m app.cli intake roles/senior_accountant.yaml", language="bash")
    if cfg["linkedin"]["adapter"] == "mock" and st.button("Load the demo", type="primary"):
        with st.spinner("Preparing the demo data…"):
            load_demo()
        st.rerun()
    st.stop()

PAGES = [
    st.Page(home, title="Home", icon=":material/home:", default=True),
    st.Page(candidates, title="Candidates", icon=":material/group:", url_path="candidates"),
    st.Page(conversations, title="Conversations", icon=":material/forum:", url_path="conversations"),
    st.Page(roles_page, title="Roles & messages", icon=":material/tune:", url_path="roles"),
]
nav = st.navigation(PAGES, position="hidden")
with st.sidebar:
    for pg in PAGES:
        st.page_link(pg, label=pg.title + (f"  ·  {len(flags)} to do" if pg.title == "Home" and len(flags) else ""))
    st.divider()
    sidebar_state()
nav.run()
