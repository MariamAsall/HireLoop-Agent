"""Team dashboard: `uv run streamlit run dashboard.py`.

Pages in the top bar: Home, Activity, Candidates, Conversations, Roles. The top bar also holds the agent's state
(with the allow-sending switch, the kill switch) and the light/dark switch. Daily limits sit in the small ring at
the bottom right.

This file only reads and shows data. Every write goes through the same calls and updates as before.
"""
import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from app import pool
from app import templates as tpl
from app.clock import CAIRO, Clock
from app.config import load_config
from app.db import connect, get_setting, set_setting
from app.guard import Guard
from app.intake import load_role
from app.sheets import QUERY

st.set_page_config(page_title="HireLoop · Recruiter", page_icon="static/logo-navy.svg", layout="wide",
                   initial_sidebar_state="collapsed")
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

# ---------- look (tokens from the HireLoop design spec) ----------
NAVY, TEAL, TEAL_STRONG, TEAL_TEXT, AMBER, AMBER_BRIGHT = (
    "#0A335B", "#5FA9C0", "#2F7A91", "#1F6F86", "#FBB400", "#FFB608")
DARK = (st.context.theme.type or "light") == "dark"
if DARK:
    BG, CARD, SURFACE, TEXT, HEAD, MUTED, LINE = "#0B1626", "#12233A", "#172B45", "#E6ECF3", "#FFFFFF", "#9AA8B8", "#24394F"
    HERO, OUT_BUBBLE, SOFT = "#12233A", TEAL_STRONG, "#1A3150"
else:
    BG, CARD, SURFACE, TEXT, HEAD, MUTED, LINE = "#F9F9FB", "#FFFFFF", "#F4F4F4", "#26385B", NAVY, "#6B6B6C", "#DEE2E6"
    HERO, OUT_BUBBLE, SOFT = NAVY, NAVY, "#E7EEF5"

# status -> label, group, text colour, background
STATUS = {
    "found": ("Shortlisted", "progress", HEAD, SOFT),
    "invited": ("Invite sent", "progress", HEAD, SOFT),
    "connected": ("Connected", "progress", HEAD, SOFT),
    "messaged": ("Job sent", "progress", HEAD, SOFT),
    "followed_up": ("Followed up", "progress", HEAD, SOFT),
    "replied": ("Replied", "replied", NAVY, "#FFE3A0"),
    "applied": ("Applied", "applied", "#FFFFFF", TEAL_STRONG),
    "not_interested": ("Not interested", "closed", MUTED, SURFACE),
    "no_response": ("No reply", "closed", MUTED, SURFACE),
    "withdrawn": ("Withdrawn", "closed", MUTED, SURFACE),
    "skipped": ("Not a match", "closed", MUTED, SURFACE),
}
GROUPS = {"all": "All", "progress": "In progress", "replied": "Replied", "applied": "Applied", "closed": "Closed"}
ROLE_STATUS = {"open": "Open", "on_hold": "On hold", "filled": "Filled"}
METHOD = {"link": "HireLoop link", "email": "CV by email", "linkedin_cv": "CV in LinkedIn chat"}
KIND = {"connection": "Connection note", "job": "Job message", "follow_up": "Follow-up", "answer": "Answer",
        "reply": "Reply"}
CARD_COLOURS = [(NAVY if not DARK else "#1B4473", "#FFFFFF", "rgba(255,255,255,.75)", "rgba(255,255,255,.22)", AMBER),
                (TEAL_STRONG, "#FFFFFF", "rgba(255,255,255,.82)", "rgba(255,255,255,.25)", AMBER),
                (AMBER, NAVY, "rgba(10,51,91,.75)", "rgba(10,51,91,.16)", NAVY)]
AVATAR = [NAVY if not DARK else "#2A5A8C", TEAL_STRONG, "#B7791F", "#5B6B8C", "#1F6F86"]


def svg_url(svg: str) -> str:
    """An inline SVG as a CSS url(); st.html drops <svg> tags, CSS backgrounds are kept."""
    from urllib.parse import quote
    return "url(\"data:image/svg+xml;utf8," + quote(svg) + "\")"


WAVE = svg_url("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1440 90' preserveAspectRatio='none'>"
               "<path d='M0,38 C240,96 480,98 720,58 C960,18 1200,8 1440,46 L1440,90 L0,90 Z' fill='" + BG + "'/></svg>")
DOODLE = svg_url(
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 260 150' fill='none' stroke='#fff' stroke-width='2.2' "
    "stroke-linecap='round' stroke-linejoin='round'>"
    "<path d='M8 128c26-6 40-30 64-30 22 0 18 26 40 26 26 0 30-46 58-58 18-8 34-4 48-14' stroke-dasharray='5 7' "
    "opacity='.7'/><path d='M206 36l46-20-18 46-10-16z'/><path d='M224 46l28-30'/>"
    "<circle cx='40' cy='40' r='14' stroke='" + TEAL + "'/><path d='M33 40l5 5 9-10' stroke='" + TEAL + "'/>"
    "<path d='M118 26l4 9 10 1-7 7 2 10-9-5-9 5 2-10-7-7 10-1z' stroke='" + AMBER + "'/></svg>")


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def pct(a: int, b: int) -> str:
    return f"{a / b:.0%}" if b else "–"


def pill(status: str) -> str:
    label_, _, fg, bg = STATUS.get(status, (status, "", HEAD, SURFACE))
    return f"<span class='pill' style='color:{fg};background:{bg}'>{label_}</span>"


def label(status: str) -> str:
    return STATUS.get(status, (status,))[0]


def initials(name: str) -> str:
    parts = [p for p in re.split(r"\s+", str(name)) if p]
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper() if parts else "?"


def colour_for(name: str) -> str:
    return AVATAR[sum(map(ord, str(name))) % len(AVATAR)]


def when(ts) -> str:
    if ts is None or (not isinstance(ts, str) and pd.isna(ts)) or ts == "":
        return ""
    return pd.to_datetime(ts).strftime("%d %b, %H:%M")


def heading(text: str, right: str = "") -> None:
    st.html(f"<div class='h2row'><div class='h2'>{text}</div><div class='h2r'>{right}</div></div>")


st.html(f"""<style>
.stApp {{background: {BG};}}
[data-testid="stHeader"] {{display: none;}}
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"] {{display: none;}}
.block-container {{padding-top: 0.9rem; padding-bottom: 5rem; max-width: 1240px;}}
h1, h2, h3, h4 {{color: {HEAD};}}

/* top bar */
.st-key-topbar {{background: {CARD}; border: 1px solid {LINE}; border-radius: 18px; padding: 8px 14px;
  margin-bottom: 18px; position: sticky; top: 8px; z-index: 50;}}
.logo {{height: 28px; display: block; margin: 2px 0 0 4px;}}
.st-key-topbar [data-testid="stPageLink"] a {{border-radius: 999px; padding: 7px 13px; justify-content: center;}}
.st-key-topbar [data-testid="stPageLink"] a [data-testid="stIconMaterial"] {{display: none;}}
.st-key-topbar [data-testid="stPageLink"] a span, .st-key-topbar [data-testid="stPageLink"] a p {{
  font-weight: 600; font-size: .93rem; color: {TEXT}; white-space: nowrap;}}
.st-key-topbar [data-testid="stPageLink"] a:hover {{background: {SURFACE};}}
/* keep the logo clear of the links: fixed logo column, links shrink before they overlap */
.st-key-topbar > [data-testid="stHorizontalBlock"], .st-key-topbar [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]) {{flex-wrap: nowrap !important;}}
.st-key-topbar [data-testid="stPageLink"] a {{gap: 0; margin: 0 4px;}}
.st-key-topbar [data-testid="stPageLink"] a > span:has(> [data-testid="stIconMaterial"]) {{display: none;}}
.st-key-topbar [data-testid="stColumn"]:nth-child(2) {{padding-left: 10px;}}
.st-key-topbar [data-testid="stColumn"]:first-child {{flex: 0 0 112px !important; min-width: 112px;}}
.st-key-topbar [data-testid="stColumn"]:nth-child(2) {{flex: 1 1 auto !important; width: auto !important; min-width: 0;}}
.st-key-topbar [data-testid="stColumn"]:nth-child(n+3) {{flex: 0 0 auto !important; width: auto !important;}}
.st-key-topbar [data-testid="stColumn"]:nth-child(2) [data-testid="stHorizontalBlock"],
.st-key-topbar [data-testid="stColumn"]:nth-child(2) [data-testid="stLayoutWrapper"] > div {{flex-wrap: nowrap;}}
@media (max-width: 1200px) {{
  .st-key-topbar [data-testid="stPageLink"] a {{padding: 7px 9px;}}
  .st-key-topbar [data-testid="stPageLink"] a span, .st-key-topbar [data-testid="stPageLink"] a p {{font-size: .88rem;}}
}}
.st-key-agent button {{border-radius: 999px; min-height: 40px; white-space: nowrap;}}
.st-key-theme button {{border-radius: 50%; width: 40px; height: 40px; min-height: 40px; padding: 0;}}

/* hero */
.hero {{position: relative; background: {HERO}; border-radius: 24px 24px 0 0; padding: 30px 38px 66px 38px;
  overflow: hidden;}}
.hero h1 {{color: #fff; font-size: 2.4rem; font-weight: 600; line-height: 1.08; margin: 0; padding: 0;}}
.hero h1 .t {{color: {TEAL};}} .hero h1 .a {{color: {AMBER_BRIGHT};}}
.hero .doodle {{position: absolute; right: 40px; top: 24px; width: 240px; height: 140px;
  background: {DOODLE} no-repeat center / contain;}}
.hero .wave {{position: absolute; left: 0; bottom: -1px; width: 100%; height: 52px;
  background: {WAVE} no-repeat center / 100% 100%;}}
.ribbon {{display: inline-flex; align-items: center; margin-top: 16px;}}
.ribbon .stub {{width: 14px; height: 40px; background: {TEAL}; border-radius: 4px 0 0 4px;}}
.ribbon .flag {{height: 40px; display: flex; align-items: center; padding: 0 44px 0 14px; background: {AMBER};
  color: {NAVY}; font-weight: 700; font-size: 1rem;
  clip-path: polygon(0 0, 100% 0, calc(100% - 16px) 50%, 100% 100%, 0 100%);}}
@media (max-width: 760px) {{ .hero {{padding: 24px 20px 60px 20px;}} .hero h1 {{font-size: 1.9rem;}}
  .hero .doodle {{display: none;}} }}

/* headings */
.h2row {{display: flex; align-items: baseline; justify-content: space-between; margin: 26px 0 10px 0;}}
.h2 {{color: {HEAD}; font-size: 1.35rem; font-weight: 700;}}
.h2r {{color: {MUTED}; font-size: .88rem; font-weight: 600;}}
.ptitle {{color: {HEAD}; font-size: 1.9rem; font-weight: 700; margin: 4px 0 14px 0;}}

/* cards and numbers */
.num {{background: {CARD}; border: 1px solid {LINE}; border-radius: 18px; padding: 16px 18px;}}
.num .v {{color: {HEAD}; font-size: 2rem; font-weight: 700; line-height: 1.1;}}
.num .l {{color: {MUTED}; font-size: .85rem; font-weight: 600; margin-top: 2px;}}
.num .d {{font-size: .78rem; font-weight: 600; margin-top: 4px;}}
.rc {{border-radius: 22px; padding: 20px 20px 18px 20px; height: 100%;}}
.rc .top {{display: flex; justify-content: space-between; align-items: flex-start; gap: 8px;}}
.rc h3 {{font-size: 1.2rem; font-weight: 700; margin: 0; padding: 0; line-height: 1.25;}}
.rc .client {{font-size: .82rem; margin-top: 3px;}}
.rc .tag {{font-size: .72rem; font-weight: 700; border-radius: 999px; padding: 3px 10px; white-space: nowrap;}}
.rc .prog {{font-size: .82rem; margin: 16px 0 6px 0;}}
.rc .track {{height: 8px; border-radius: 999px; overflow: hidden;}}
.rc .track > div {{height: 8px; border-radius: 999px;}}
.rc .row {{display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 16px;}}
.rc .row div {{font-size: .76rem;}}
.rc .row b {{display: block; font-size: 1.3rem; font-weight: 700; line-height: 1.2;}}
.todo {{background: {CARD}; border: 1px solid {LINE}; border-left: 6px solid {AMBER}; border-radius: 16px;
  padding: 14px 18px;}}
.todo .who {{color: {HEAD}; font-weight: 700; font-size: 1.02rem;}}
.todo .role {{color: {MUTED}; font-size: .82rem; font-weight: 500;}}
.todo .why {{color: {TEXT}; font-size: .92rem; margin-top: 4px;}}
.todo .said {{color: {TEXT}; background: {SURFACE}; border-radius: 12px; padding: 8px 12px; margin-top: 8px;
  font-size: .9rem;}}
.clear {{background: {CARD}; border: 1px solid {LINE}; border-radius: 16px; padding: 14px 18px; color: {HEAD};
  font-weight: 600;}}
.pill {{display: inline-block; padding: 3px 11px; border-radius: 999px; font-size: .74rem; font-weight: 600;
  white-space: nowrap;}}
.panel {{background: {CARD}; border: 1px solid {LINE}; border-radius: 20px; padding: 20px 22px; margin-bottom: 10px;}}
.foot {{color: {MUTED}; font-size: .78rem; margin-top: 22px; border-top: 1px solid {LINE}; padding-top: 10px;}}

/* candidate detail */
.who-head {{display: flex; gap: 14px; align-items: center;}}
.av {{flex: none; width: 46px; height: 46px; border-radius: 50%; color: #fff; font-weight: 700; display: flex;
  align-items: center; justify-content: center; font-size: 1rem;}}
.who-head .n, .chathead .n {{color: {HEAD}; font-weight: 700; font-size: 1.1rem;}}
.who-head .h, .chathead .h {{color: {MUTED}; font-size: .82rem;}}
.kv {{display: grid; grid-template-columns: 100px 1fr; gap: 10px 12px; margin-top: 18px; font-size: .88rem;}}
.kv .k {{color: {MUTED}; font-weight: 600;}}
.kv .v {{color: {TEXT};}}
.bar {{height: 8px; border-radius: 999px; background: {SURFACE}; overflow: hidden; margin-top: 6px;}}
.bar > div {{height: 8px; border-radius: 999px; background: {TEAL};}}
.tl {{margin: 18px 0 0 6px; border-left: 2px solid {LINE}; padding-left: 16px;}}
.tl div {{position: relative; font-size: .86rem; color: {TEXT}; margin-bottom: 10px; font-weight: 600;}}
.tl div::before {{content: ""; position: absolute; left: -23px; top: 4px; width: 10px; height: 10px;
  border-radius: 50%; background: {TEAL};}}
.tl div.off {{color: {MUTED}; font-weight: 400;}}
.tl div.off::before {{background: {LINE};}}
.tl span {{color: {MUTED}; font-size: .78rem; margin-left: 8px; font-weight: 400;}}

/* list rows (buttons styled as chat rows) */
[class*="st-key-chat_"] button, [class*="st-key-rolepick_"] button {{width: 100%; justify-content: flex-start;
  text-align: left; border-radius: 14px; border: 1px solid transparent; background: transparent;
  padding: 10px 12px 10px 64px; min-height: 64px; position: relative;}}
[class*="st-key-chat_"] button:hover, [class*="st-key-rolepick_"] button:hover {{background: {SURFACE};
  border-color: transparent;}}
[class*="st-key-chat_"] button div, [class*="st-key-rolepick_"] button div {{width: 100%; overflow: hidden;
  justify-content: flex-start; text-align: left;}}
[class*="st-key-chat_"] button p, [class*="st-key-rolepick_"] button p {{text-align: left; font-size: .82rem;
  color: {MUTED}; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin: 0;}}
[class*="st-key-chat_"] button strong, [class*="st-key-rolepick_"] button strong {{color: {HEAD}; font-size: .95rem;}}
[class*="st-key-chat_"] button::before, [class*="st-key-rolepick_"] button::before {{position: absolute; left: 12px;
  top: 50%; transform: translateY(-50%); width: 40px; height: 40px; border-radius: 50%; color: #fff;
  font-weight: 700; font-size: .85rem; display: flex; align-items: center; justify-content: center;}}
.st-key-chatlist, .st-key-rolelist {{background: {CARD}; border: 1px solid {LINE} !important; border-radius: 20px;
  padding: 8px;}}

/* chat window */
.st-key-chatwin {{background: {CARD}; border: 1px solid {LINE}; border-radius: 20px; overflow: hidden; gap: 0;}}
.chathead {{display: flex; gap: 12px; align-items: center; padding: 12px 18px; border-bottom: 1px solid {LINE};}}
.chathead .r {{margin-left: auto;}}
.st-key-chatbody {{background: {SURFACE}; padding: 4px 16px 10px 16px;}}
.dayline {{text-align: center; margin: 12px 0 4px 0;}}
.dayline span {{background: {CARD}; color: {MUTED}; font-size: .72rem; font-weight: 600; border-radius: 999px;
  padding: 3px 10px;}}
.msg {{display: flex; margin: 4px 0;}}
.msg.out {{justify-content: flex-end;}}
.bubble {{max-width: 74%; border-radius: 16px; padding: 9px 13px 6px 13px; font-size: .9rem; line-height: 1.45;}}
.msg.out .bubble {{background: {OUT_BUBBLE}; color: #fff; border-bottom-right-radius: 4px;}}
.msg.in .bubble {{background: {CARD}; color: {TEXT}; border-bottom-left-radius: 4px; border: 1px solid {LINE};}}
.bubble .kind {{font-size: .7rem; font-weight: 700; opacity: .75; margin-bottom: 2px;}}
.bubble .t {{font-size: .68rem; opacity: .7; text-align: right; margin-top: 3px;}}
[class*="st-key-rcpt_"] {{align-items: flex-end;}}
[class*="st-key-rcpt_"] button {{min-height: 24px; padding: 0 10px; font-size: .72rem; border-radius: 999px;
  background: transparent;}}
[class*="st-key-rcpt_"] button p {{font-size: .72rem;}}
.composer {{margin: 10px 16px 12px 16px; border: 1px solid {LINE}; border-radius: 999px; padding: 9px 16px;
  color: {MUTED}; font-size: .85rem; background: {CARD};}}

/* template preview */
.tbubble {{background: {OUT_BUBBLE}; color: #fff; border-radius: 16px; border-bottom-right-radius: 4px;
  padding: 12px 14px; font-size: .9rem; line-height: 1.55; margin: 4px 0 2px auto; max-width: 92%;}}
.tbubble .ph {{background: {AMBER}; color: {NAVY}; border-radius: 6px; padding: 0 5px; font-weight: 600;
  font-size: .8rem;}}
.tlabel {{color: {MUTED}; font-size: .76rem; font-weight: 700; text-align: right; margin-top: 14px;}}

/* daily limits ring, bottom right */
.st-key-limits {{position: fixed; right: 22px; bottom: 20px; z-index: 1000; width: auto !important;}}
.st-key-limits button {{width: 44px; height: 44px; min-height: 44px; border-radius: 50%; padding: 0;
  border: none; box-shadow: 0 4px 14px rgba(0,0,0,.18);}}
.st-key-limits button [data-testid="stIconMaterial"] {{display: none;}}
</style>""")


# ---------- data ----------
roles = conn.execute("SELECT id, title, status, target_count FROM roles ORDER BY created_at").fetchall()
role_info = {r["id"]: load_role(conn, r["id"]) for r in roles}
role_title = {r["id"]: r["title"] for r in roles}


def client_of(rid: str) -> str:
    role = role_info[rid]
    return role["client_name"] + ("" if role["client_visible"] else " (confidential)")


def role_label(rid: str) -> str:
    return f"{role_title[rid]} · {role_info[rid]['client_name']}"


def counts(frame: pd.DataFrame) -> dict:
    return {"found": len(frame), "invited": int(frame["invited_at"].notna().sum()),
            "accepted": int((frame["invited_at"].notna() & frame["connected_at"].notna()).sum()),
            "connected": int(frame["connected_at"].notna().sum()), "messaged": int(frame["messaged_at"].notna().sum()),
            "replied": int(frame["replied_at"].notna().sum()), "applied": int((frame["status"] == "applied").sum()),
            "contacted": int((~frame["status"].isin(["found", "skipped"])).sum())}


df_all = (pd.read_sql_query(QUERY.replace("SELECT rc.role_id,", "SELECT rc.role_id, rc.source, rc.found_at, "
                                          "rc.closed_at,"), conn) if roles else pd.DataFrame())
flags = df_all[df_all["needs_human"] == 1] if len(df_all) else df_all


# ---------- top bar pieces ----------
def agent_state() -> tuple[str, str, str]:
    if bool(get_setting(conn, "kill_switch", False)):
        return "#F87171", "Stopped", "Nothing is sent."
    if get_setting(conn, f"paused:{account}"):
        return AMBER, "Paused", "Paused for safety."
    if get_setting(conn, f"slow:{account}"):
        return AMBER, "Slowed", "Limits halved."
    if guard.in_active_hours():
        return "#4ADE80", "Working", "Contacting candidates."
    p = cfg["pacing"]
    return TEAL, "Resting", f"Back Sun–Thu, {p['active_start']}–{p['active_end']} Cairo."


def agent_popover() -> None:
    dot, head, sub = agent_state()
    st.html(f"<style>.st-key-agent button p::first-letter {{color: {dot};}}</style>")
    with st.container(key="agent"):
        with st.popover(f"● {head}", width="stretch"):
            st.html(f"<div style='font-weight:700;color:{HEAD}'><span style='color:{dot}'>●</span> {head}</div>"
                    f"<div style='color:{MUTED};font-size:.85rem'>{sub}</div>")
            kill_now = bool(get_setting(conn, "kill_switch", False))
            allow = st.toggle("Allow sending", value=not kill_now, key="allow_sending")
            if allow == kill_now:
                set_setting(conn, "kill_switch", not allow)
                st.rerun()
            paused = get_setting(conn, f"paused:{account}")
            if paused:
                st.error(f"Paused: {paused}")
                if st.button("Clear the pause", width="stretch"):
                    set_setting(conn, f"paused:{account}", None)
                    st.rerun()
            slow = get_setting(conn, f"slow:{account}")
            if slow:
                st.warning(f"Limits halved: {slow}")


SLUGS = ["", "dashboard", "candidates", "conversations", "roles", "talent-pool"]


def theme_button() -> None:
    if st.button("", icon=":material/light_mode:" if DARK else ":material/dark_mode:", key="theme",
                 help="Light mode" if DARK else "Dark mode"):
        st.session_state["set_theme"] = "Light" if DARK else "Dark"
    want = st.session_state.pop("set_theme", None)
    if want:
        # Streamlit keeps the chosen theme in localStorage, one key per page path: set it for every page, reload.
        components.html(f"""<script>
const w = window.parent, slugs = {json.dumps(SLUGS)};
let path = w.location.pathname.replace(/\\/$/, '');
for (const s of slugs) {{ if (s && path.endsWith('/' + s)) {{ path = path.slice(0, -(s.length + 1)); break; }} }}
for (const s of slugs) {{
  const p = s ? path + '/' + s : (path || '') + '/';
  for (const k of [p, p.replace(/\\/$/, '') || '/']) w.localStorage.setItem('stActiveTheme-' + k + '-v2', JSON.stringify('{want}'));
}}
w.location.reload();
</script>""", height=0)


def limits_ring() -> None:
    last_day = conn.execute("SELECT MAX(day) FROM action_log WHERE ok=1").fetchone()[0]
    rows = []
    for action, name in (("invite", "Invites"), ("message", "Messages"), ("profile_view", "Profile views")):
        used = guard.used(action, last_day) if last_day else 0
        rows.append((name, used, max(1, guard.cap(action))))
    top = max(u / c for _, u, c in rows)
    deg = round(360 * min(1.0, top))
    ring = AMBER if top < .9 else "#F87171"
    st.html(f"<style>.st-key-limits button {{background: radial-gradient({CARD} 55%, transparent 56%), "
            f"conic-gradient({ring} {deg}deg, {LINE} 0) !important;}}</style>")
    with st.container(key="limits"):
        with st.popover(" ", help="Daily limits"):
            st.markdown("**Daily limits**")
            st.caption(f"Last working day · {last_day or 'none yet'}")
            for name, used, cap in rows:
                st.progress(min(1.0, used / cap), text=f"{name}: {used} / {cap}")
            p = cfg["pacing"]
            st.caption(f"Sun–Thu, {p['active_start']}–{p['active_end']} Cairo · "
                       f"{p['min_gap_seconds']}–{p['max_gap_seconds']} s between actions")
            st.caption(f"LinkedIn {cfg['linkedin']['adapter']} · dry run {cfg['linkedin']['dry_run']} · "
                       f"allowlist {cfg['linkedin']['allowlist_mode']}")


def open_chat(rid: str, name: str) -> None:
    st.session_state["chat"] = (rid, name)
    st.switch_page(PAGES["conversations"])


# ---------- home ----------
def home() -> None:
    tot = counts(df_all)
    open_roles = sum(r["status"] == "open" for r in roles)
    need = len(flags)
    st.html(f"<div class='hero'><div class='doodle'></div><h1><span class='t'>Your hiring,</span> "
            f"<span class='a'>at a glance.</span></h1><div class='ribbon'><span class='stub'></span>"
            f"<span class='flag'>{need} to reply · {open_roles} open {'role' if open_roles == 1 else 'roles'}</span>"
            f"</div><div class='wave'></div></div>")

    heading("Needs your reply", str(need))
    if not need:
        st.html("<div class='clear'>All clear</div>")
    for _, f in flags.iterrows():
        said = conn.execute(
            "SELECT m.text FROM messages m JOIN role_candidates rc ON rc.id=m.role_candidate_id "
            "JOIN candidates c ON c.id=rc.candidate_id WHERE rc.role_id=? AND c.name=? AND m.direction='in' "
            "ORDER BY m.id DESC LIMIT 1", (f["role_id"], f["candidate"])).fetchone()
        x, y = st.columns([5, 1.25], vertical_alignment="center")
        note = str(f["human_note"] or "")
        x.html(f"<div class='todo'><div class='who'>{esc(f['candidate'])} "
               f"<span class='role'>· {esc(role_label(f['role_id']))}</span></div>"
               f"<div class='why'>{esc(note[:1].upper() + note[1:])}</div>"
               + (f"<div class='said'>“{esc(said[0])}”</div>" if said else "") + "</div>")
        with y:
            if st.button("Open chat", key=f"go{f['role_id']}{f['candidate']}", width="stretch",
                         icon=":material/forum:"):
                open_chat(f["role_id"], f["candidate"])
            if st.button("Mark as handled", key=f"done{f['role_id']}{f['candidate']}", width="stretch",
                         type="primary"):
                conn.execute("UPDATE role_candidates SET needs_human=0 WHERE role_id=? AND candidate_id="
                             "(SELECT id FROM candidates WHERE name=?)", (f["role_id"], f["candidate"]))
                conn.commit()
                st.rerun()

    heading("Overview")
    nums = [(tot["contacted"], "Contacted"), (tot["replied"], "Replied"), (tot["applied"], "Applied"),
            (pct(tot["accepted"], tot["invited"]), "Invites accepted")]
    for col, (v, lab) in zip(st.columns(4), nums):
        col.html(f"<div class='num'><div class='v'>{v}</div><div class='l'>{lab}</div></div>")

    heading("Roles")
    for start in range(0, len(roles), 3):
        cols = st.columns(3)
        for i, r in enumerate(roles[start:start + 3]):
            role = role_info[r["id"]]
            c = counts(df_all[df_all["role_id"] == r["id"]])
            done = min(100, round(100 * c["contacted"] / max(1, r["target_count"])))
            bg, fg, soft, track, bar = CARD_COLOURS[(start + i) % 3]
            approved = tpl.approved(conn, r["id"])
            tag_bg, tag_fg = ("rgba(255,255,255,.95)", NAVY) if fg == "#FFFFFF" else (NAVY, "#fff")
            tag = ROLE_STATUS.get(r["status"], r["status"]) if approved else "To approve"
            cols[i].html(
                f"<div class='rc' style='background:{bg};color:{fg}'>"
                f"<div class='top'><h3 style='color:{fg}'>{esc(r['title'])}</h3>"
                f"<span class='tag' style='background:{tag_bg};color:{tag_fg}'>{tag}</span></div>"
                f"<div class='client' style='color:{soft}'>{esc(client_of(r['id']))} · {METHOD[role['apply_method']]}"
                f"</div><div class='prog' style='color:{soft}'><b style='color:{fg}'>{c['contacted']}</b> "
                f"/ {r['target_count']} contacted</div>"
                f"<div class='track' style='background:{track}'><div style='width:{done}%;background:{bar}'></div></div>"
                f"<div class='row'><div style='color:{soft}'><b style='color:{fg}'>{c['invited']}</b>invited</div>"
                f"<div style='color:{soft}'><b style='color:{fg}'>{pct(c['accepted'], c['invited'])}</b>accepted</div>"
                f"<div style='color:{soft}'><b style='color:{fg}'>{c['replied']}</b>replied</div>"
                f"<div style='color:{soft}'><b style='color:{fg}'>{c['applied']}</b>applied</div></div></div>")

    heading("Funnel")
    with st.container(border=True):
        stages = ["Shortlisted", "Connected", "Got the job", "Replied", "Applied"]
        vals = [tot["found"], tot["connected"], tot["messaged"], tot["replied"], tot["applied"]]
        main = "#7FA6CC" if DARK else NAVY
        fdf = pd.DataFrame({"stage": stages, "people": vals, "colour": [main, main, main, TEAL, AMBER]})
        bars = alt.Chart(fdf).mark_bar(cornerRadiusEnd=8, height=26).encode(
            x=alt.X("people:Q", title=None, axis=None, scale=alt.Scale(domain=[0, max(vals + [1]) * 1.08])),
            y=alt.Y("stage:N", sort=stages, title=None,
                    axis=alt.Axis(labelFontSize=13, labelColor=HEAD, labelFontWeight=600, ticks=False, domain=False,
                                  labelLimit=220, labelPadding=12, minExtent=130)),
            color=alt.Color("colour:N", scale=None), tooltip=["stage", "people"])
        text = bars.mark_text(align="left", dx=8, fontSize=13, fontWeight="bold").encode(
            text="people:Q", color=alt.value(HEAD))
        st.altair_chart((bars + text).properties(height=210, background="transparent").configure(font="Montserrat")
                        .configure_view(stroke=None), width="stretch")

    ps = pool.stats(conn, cfg, datetime.now(CAIRO))
    st.html(f"<div class='foot'>Talent pool · {ps['in_pool']} profiles · {ps['picked_from_pool']} picks from the pool · "
            f"{ps['forgotten']} removed on request · kept {ps['retention_days']} days</div>")


# ---------- activity ----------
METRICS = [("screened", "Screened"), ("found_at", "Shortlisted"), ("invited_at", "Invites"),
           ("connected_at", "Connected"), ("messaged_at", "Job sent"), ("replied_at", "Replies"),
           ("applied_at", "Applied")]
NAMES = dict(METRICS)


def activity_events(rid: str | None) -> pd.DataFrame:
    rc = df_all if rid is None else df_all[df_all["role_id"] == rid]
    frames = []
    for col, _ in METRICS[1:]:
        ts = rc.loc[rc["status"] == "applied", "closed_at"] if col == "applied_at" else rc[col]
        frames.append(pd.DataFrame({"metric": col, "ts": ts.dropna()}))
    q = "SELECT screened_at AS ts FROM screened" + (" WHERE role_id=?" if rid else "")
    sc = pd.read_sql_query(q, conn, params=(rid,) if rid else None)
    frames.append(pd.DataFrame({"metric": "screened", "ts": sc["ts"].dropna()}))
    ev = pd.concat(frames, ignore_index=True)
    ev = ev[ev["ts"].astype(str).str.len() > 0]
    ev["ts"] = pd.to_datetime(ev["ts"], format="ISO8601", utc=True, errors="coerce").dt.tz_convert(CAIRO)
    return ev.dropna(subset=["ts"])


def bucket(ts: pd.Series, by: str) -> pd.Series:
    d = ts.dt.tz_localize(None).dt.normalize()
    if by == "Week":   # the Cairo working week starts on Sunday
        return d - pd.to_timedelta((d.dt.weekday + 1) % 7, unit="D")
    if by == "Month":
        return d.dt.to_period("M").dt.to_timestamp()
    return d


def period_name(t: pd.Timestamp, by: str) -> str:
    if by == "Week":
        return f"{t:%d %b} – {t + pd.Timedelta(days=6):%d %b}"
    if by == "Month":
        return f"{t:%B %Y}"
    return f"{t:%a %d %b}"


# ---------- cost model (numbers from docs/cost_estimate.md, prices checked 20 Dec 2026) ----------
# For 50 candidates the agent makes ~255k input and ~97k output tokens; ~4k/2k of that is per role (intake and
# templates), the rest grows with the number of candidates. One LinkedIn sender account carries ~300 invites a
# month. Its fixed cost is the Sales Navigator seat (~$90 a month yearly, for invitation notes) plus the
# LinkedIn connection: $0 with the free self-hosted library, ~$55 a month with Unipile.
COST_SIZES = [10, 50, 100, 500]
TOKENS_FIXED = (4_000, 2_000)
TOKENS_PER_CANDIDATE = ((255_000 - 4_000) / 50, (97_000 - 2_000) / 50)
MODELS = {"Gemini Flash": (1.50, 9.00), "Gemini Flash-Lite": (0.25, 1.50)}
SEAT_MONTHLY, INVITES_PER_MONTH = 90.0, 300
CONNECTIONS = {"Free library": 0.0, "Unipile": 55.0}
TOOLS = "LinkedIn tools"


def cost_rows(model: str, connection: str = "Free library") -> pd.DataFrame:
    price_in, price_out = MODELS[model]
    account_monthly = SEAT_MONTHLY + CONNECTIONS[connection]
    rows = []
    for n in COST_SIZES:
        tin = TOKENS_FIXED[0] + TOKENS_PER_CANDIDATE[0] * n
        tout = TOKENS_FIXED[1] + TOKENS_PER_CANDIDATE[1] * n
        ai = tin / 1e6 * price_in + tout / 1e6 * price_out
        tools = account_monthly * n / INVITES_PER_MONTH
        months = n / INVITES_PER_MONTH
        rows.append({"Candidates": n, "AI": ai, TOOLS: tools, "Total": ai + tools,
                     "Per candidate": (ai + tools) / n,
                     "Time on one account": f"{max(1, round(months * 22))} working days" if months < 1
                     else f"{months:.1f} months"})
    return pd.DataFrame(rows)


def stat(col, value, name, sub: str = "", colour: str = "") -> None:
    col.html(f"<div class='num'><div class='v' style='{f'color:{colour}' if colour else ''}'>{value}</div>"
             f"<div class='l'>{name}</div>" + (f"<div class='d' style='color:{MUTED}'>{sub}</div>" if sub else "")
             + "</div>")


def chart_cfg(ch, height: int):
    return ch.properties(height=height, background="transparent").configure(font="Montserrat").configure_view(
        stroke=None).configure_axis(labelColor=TEXT, titleColor=MUTED, gridColor=LINE, domain=False, ticks=False)


def dashboard_page() -> None:
    st.html("<div class='ptitle'>Dashboard</div>")
    rid = st.selectbox("Role", ["all"] + [r["id"] for r in roles], label_visibility="collapsed", key="dash_role",
                       format_func=lambda x: "All roles" if x == "all" else role_label(x))
    frame = df_all if rid == "all" else df_all[df_all["role_id"] == rid]
    c = counts(frame)
    k = st.columns(5)
    stat(k[0], c["invited"], "Invites sent")
    stat(k[1], pct(c["accepted"], c["invited"]), "Acceptance rate", f"{c['accepted']} of {c['invited']}")
    stat(k[2], pct(c["replied"], c["messaged"]), "Reply rate", f"{c['replied']} of {c['messaged']}")
    stat(k[3], c["applied"], "Applications", f"{pct(c['applied'], c['contacted'])} of contacted")
    stat(k[4], len(frame), "Shortlisted", f"{int((frame['source'] == 'pool').sum())} from the pool")

    main = "#7FA6CC" if DARK else NAVY
    heading("By role")
    per = []
    for r in roles:
        cc = counts(df_all[df_all["role_id"] == r["id"]])
        per.append({"role": role_label(r["id"]), "Applications": cc["applied"], "Replies": cc["replied"],
                    "Contacted": cc["contacted"],
                    "Acceptance": cc["accepted"] / cc["invited"] if cc["invited"] else None,
                    "Reply rate": cc["replied"] / cc["messaged"] if cc["messaged"] else None})
    per = pd.DataFrame(per)
    a, b = st.columns(2)
    with a, st.container(border=True):
        st.markdown("**Applications per role**")
        long = per.melt(id_vars="role", value_vars=["Contacted", "Replies", "Applications"], var_name="what",
                        value_name="n")
        whats = ["Contacted", "Replies", "Applications"]
        ch = alt.Chart(long).mark_bar(cornerRadiusEnd=5, height=14).encode(
            y=alt.Y("role:N", title=None, axis=alt.Axis(labelLimit=200)), yOffset=alt.YOffset("what:N", sort=whats),
            x=alt.X("n:Q", title=None),
            color=alt.Color("what:N", sort=whats, title=None,
                            scale=alt.Scale(domain=whats, range=[main, TEAL, AMBER]),
                            legend=alt.Legend(orient="top", labelColor=TEXT)),
            tooltip=["role", "what", "n"])
        st.altair_chart(chart_cfg(ch, 260), width="stretch")
    with b, st.container(border=True):
        st.markdown("**Acceptance and reply rate per role**")
        long = per.melt(id_vars="role", value_vars=["Acceptance", "Reply rate"], var_name="what",
                        value_name="rate").dropna()
        ch = alt.Chart(long).mark_bar(cornerRadiusEnd=5, height=16).encode(
            y=alt.Y("role:N", title=None, axis=alt.Axis(labelLimit=200)), yOffset="what:N",
            x=alt.X("rate:Q", title=None, axis=alt.Axis(format="%"), scale=alt.Scale(domain=[0, 1])),
            color=alt.Color("what:N", title=None, scale=alt.Scale(domain=["Acceptance", "Reply rate"],
                                                                  range=[TEAL, AMBER]),
                            legend=alt.Legend(orient="top", labelColor=TEXT)),
            tooltip=["role", "what", alt.Tooltip("rate:Q", format=".0%")])
        st.altair_chart(chart_cfg(ch, 260), width="stretch")

    a, b = st.columns(2)
    with a, st.container(border=True):
        st.markdown("**Where candidates are now**")
        grp = frame["status"].map(lambda s: GROUPS[STATUS.get(s, ('', 'closed'))[1]]).value_counts().reset_index()
        grp.columns = ["group", "n"]
        order = ["In progress", "Replied", "Applied", "Closed"]
        base = alt.Chart(grp).encode(
            theta=alt.Theta("n:Q", stack=True),
            color=alt.Color("group:N", sort=order, title=None,
                            scale=alt.Scale(domain=order, range=[main, TEAL, AMBER, "#B8C2CE" if not DARK else "#3A4F66"]),
                            legend=alt.Legend(orient="right", labelColor=TEXT, labelFontSize=12)),
            tooltip=["group", "n"])
        donut = base.mark_arc(innerRadius=62, outerRadius=105, cornerRadius=4, padAngle=0.015)
        st.altair_chart(chart_cfg(donut, 250), width="stretch")
    with b, st.container(border=True):
        st.markdown("**Match scores**")
        sc = frame[["score"]].dropna()
        ch = alt.Chart(sc).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, color=TEAL).encode(
            x=alt.X("score:Q", bin=alt.Bin(step=10, extent=[0, 100]), title="Match (out of 100)"),
            y=alt.Y("count():Q", title=None), tooltip=[alt.Tooltip("count():Q", title="People")])
        rule = alt.Chart(pd.DataFrame({"x": [cfg["workflow"]["min_score_to_contact"]]})).mark_rule(
            color=AMBER, strokeDash=[5, 4], size=2).encode(x="x:Q")
        st.altair_chart(chart_cfg(ch + rule, 250), width="stretch")

    heading("Activity")
    by = st.segmented_control("Group by", ["Day", "Week", "Month"], default="Day", label_visibility="collapsed",
                              key="act_by") or "Day"
    ev = activity_events(None if rid == "all" else rid)
    if len(ev):
        ev["period"] = bucket(ev["ts"], by)
        table = ev.pivot_table(index="period", columns="metric", values="ts", aggfunc="count", fill_value=0)
        for col, _ in METRICS:
            if col not in table:
                table[col] = 0
        table = table[[cc for cc, _ in METRICS]].sort_index()
        with st.container(border=True):
            keep = ["found_at", "invited_at", "replied_at", "applied_at"]
            long = table.reset_index().melt(id_vars="period", var_name="metric", value_name="n")
            long = long[long["metric"].isin(keep)]
            long["what"] = long["metric"].map(NAMES)
            long["label"] = long["period"].map(lambda t: period_name(t, by))
            order = [period_name(t, by) for t in table.index]
            whats = [NAMES[kk] for kk in keep]
            ch = alt.Chart(long).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
                x=alt.X("label:N", sort=order, title=None, axis=alt.Axis(labelAngle=0 if by != "Day" else -35,
                                                                         labelLimit=140)),
                xOffset=alt.XOffset("what:N", sort=whats), y=alt.Y("n:Q", title=None),
                color=alt.Color("what:N", sort=whats, title=None,
                                scale=alt.Scale(domain=whats, range=[main, "#3E6A97" if DARK else "#9DBAD6", TEAL, AMBER]),
                                legend=alt.Legend(orient="top", labelColor=TEXT, labelFontSize=12)),
                tooltip=[alt.Tooltip("label:N", title=by), alt.Tooltip("what:N", title="What"),
                         alt.Tooltip("n:Q", title="Count")])
            st.altair_chart(chart_cfg(ch, 280), width="stretch")
        with st.expander(f"Numbers per {by.lower()}"):
            out = table.sort_index(ascending=False).reset_index()
            out.insert(0, by, out["period"].map(lambda t: period_name(t, by)))
            st.dataframe(out.drop(columns="period").rename(columns=NAMES), hide_index=True, width="stretch")

    heading("Cost estimate per role", "AI + LinkedIn tools")
    m, c = st.columns([1, 1])
    with m:
        model = st.segmented_control("AI model", list(MODELS), default="Gemini Flash", key="cost_model") or "Gemini Flash"
    with c:
        default_conn = "Unipile" if cfg["linkedin"]["adapter"] == "unipile" else "Free library"
        connection = st.segmented_control("LinkedIn connection", list(CONNECTIONS), default=default_conn,
                                          key="cost_conn") or default_conn
    cr = cost_rows(model, connection)
    k = st.columns(len(COST_SIZES))
    for col, (_, row) in zip(k, cr.iterrows()):
        stat(col, f"${row['Total']:,.0f}" if row["Total"] >= 10 else f"${row['Total']:,.2f}",
             f"{row['Candidates']} candidates", f"AI ${row['AI']:,.2f} · tools ${row[TOOLS]:,.0f}")
    a, b = st.columns([1.2, 1])
    with a, st.container(border=True):
        long = cr.melt(id_vars="Candidates", value_vars=["AI", TOOLS], var_name="part", value_name="usd")
        long["size"] = long["Candidates"].astype(str)
        ch = alt.Chart(long).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=46).encode(
            x=alt.X("size:N", sort=[str(n) for n in COST_SIZES], title="Candidates", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("usd:Q", title=None, axis=alt.Axis(format="$,.0f")),
            color=alt.Color("part:N", title=None, scale=alt.Scale(domain=["AI", TOOLS],
                                                                  range=[AMBER, main]),
                            legend=alt.Legend(orient="top", labelColor=TEXT)),
            tooltip=["size", "part", alt.Tooltip("usd:Q", format="$,.2f")])
        st.altair_chart(chart_cfg(ch, 260), width="stretch")
    with b:
        show = cr.copy()
        for col in ("AI", TOOLS, "Total", "Per candidate"):
            show[col] = show[col].map(lambda v: f"${v:,.2f}")
        st.dataframe(show, hide_index=True, width="stretch")
        monthly = SEAT_MONTHLY + CONNECTIONS[connection]
        st.caption(f"One sender account ≈ ${monthly:,.0f} a month for ~300 invites "
                   + ("(Sales Navigator $90 + Unipile $55). " if CONNECTIONS[connection] else "(Sales Navigator only). ")
                   + "Gemini free tier = $0 AI. Details in docs/cost_estimate.md.")


# ---------- export ----------
def to_pdf(frame: pd.DataFrame, title: str) -> bytes:
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    def clean(x) -> str:
        s = "" if x is None or (not isinstance(x, str) and pd.isna(x)) else str(x)
        return s.encode("latin-1", "replace").decode("latin-1")

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(True, 12)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.set_text_color(10, 51, 91)
    pdf.cell(0, 10, clean(title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(110, 110, 110)
    pdf.cell(0, 5, f"HireLoop recruiter - exported {datetime.now(CAIRO):%d %b %Y %H:%M} - {len(frame)} rows",
             new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.set_text_color(38, 56, 91)
    head = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=(10, 51, 91))
    with pdf.table(text_align="LEFT", line_height=4.6, first_row_as_headings=True, headings_style=head,
                   cell_fill_color=(244, 244, 244), cell_fill_mode="ROWS") as t:
        t.row([clean(c) for c in frame.columns])
        for _, r in frame.iterrows():
            t.row([clean(v)[:110] for v in r.tolist()])
    return bytes(pdf.output())


def crm_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """Contacts in the column names most CRMs (HubSpot, Salesforce, Zoho, Pipedrive) map on import."""
    names = frame["Name"].fillna("").str.split(n=1)
    return pd.DataFrame({
        "First Name": names.str[0], "Last Name": names.str[1].fillna(""),
        "Job Title": frame.get("Current job", ""), "Company": frame.get("Company", ""),
        "LinkedIn URL": frame.get("LinkedIn", ""), "Lead Status": frame.get("Status", ""),
        "Lead Source": "HireLoop recruiter agent", "Role": frame.get("Role", ""),
        "Notes": frame.get("Why", ""), "Match Score": frame.get("Match", "")})


def export_bar(frame: pd.DataFrame, name: str, title: str) -> None:
    stamp = f"{datetime.now(CAIRO):%Y-%m-%d}"
    a, b, c = st.columns(3)
    a.download_button("PDF", to_pdf(frame, title), f"{name}-{stamp}.pdf", "application/pdf",
                      icon=":material/picture_as_pdf:", width="stretch", key=f"pdf_{name}")
    b.download_button("Google Sheets", frame.to_csv(index=False).encode("utf-8"), f"{name}-{stamp}.csv",
                      "text/csv", icon=":material/table_view:", width="stretch", key=f"csv_{name}",
                      help="Open in Google Sheets: File › Import › Upload.")
    c.download_button("CRM", crm_rows(frame).to_csv(index=False).encode("utf-8"),
                      f"{name}-crm-{stamp}.csv", "text/csv", icon=":material/contacts:", width="stretch",
                      key=f"crm_{name}", help="Contacts in HubSpot / Salesforce / Zoho / Pipedrive import columns.")


def export_frame(view: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({
        "Name": view["candidate"], "Role": view["role_id"].map(role_label), "Match": view["score"],
        "Status": view["status"].map(label), "Current job": view["headline"], "Company": view["current_company"],
        "Why": view["reason"], "Shortlisted": view["found_at"].astype(str).str[:10],
        "Invited": view["invited_at"].fillna("").astype(str).str[:10],
        "Replied": view["replied_at"].fillna("").astype(str).str[:10], "LinkedIn": view["profile_url"]})


# ---------- candidates ----------
def candidates() -> None:
    st.html("<div class='ptitle'>Candidates</div>")
    a, b = st.columns([1, 1])
    rid = a.selectbox("Role", ["all"] + [r["id"] for r in roles], label_visibility="collapsed", key="cand_role",
                      format_func=lambda x: "All roles" if x == "all" else role_label(x))
    search = b.text_input("Search", placeholder="Search by name, company or skill", label_visibility="collapsed",
                          key="cand_q")
    view = df_all if rid == "all" else df_all[df_all["role_id"] == rid]

    # when they were shortlisted: overall, or one day / week / month
    p1, p2 = st.columns([1, 1.4])
    by = p1.segmented_control("Period", ["Overall", "Day", "Week", "Month"], default="Overall", key="cand_by",
                              label_visibility="collapsed") or "Overall"
    if by != "Overall":
        ts = pd.to_datetime(view["found_at"], format="ISO8601", utc=True, errors="coerce").dt.tz_convert(CAIRO)
        per = bucket(ts, by)
        options = sorted(per.dropna().unique(), reverse=True)
        if options:
            pick_p = p2.selectbox("When", options, key=f"cand_when_{by}", label_visibility="collapsed",
                                  format_func=lambda t: f"{period_name(pd.Timestamp(t), by)}  ·  "
                                                        f"{int((per == t).sum())} shortlisted")
            view = view[per == pick_p]

    grp = view["status"].map(lambda s: STATUS.get(s, ("", "closed"))[1])
    opts = [g for g in GROUPS if g == "all" or (grp == g).any()]
    pick = st.segmented_control(
        "Show", opts, default="all", label_visibility="collapsed", key="cand_grp",
        format_func=lambda g: f"{GROUPS[g]}  {len(view) if g == 'all' else int((grp == g).sum())}")
    if pick and pick != "all":
        view = view[grp == pick]
    if search:
        blob = (view["candidate"].fillna("") + " " + view["headline"].fillna("") + " "
                + view["current_company"].fillna("") + " " + view["reason"].fillna("")).str.lower()
        view = view[blob.str.contains(search.lower(), regex=False)]
    view = view.reset_index(drop=True)
    if not len(view):
        st.info("Nobody here.")
        return

    left, right = st.columns([1.2, 1], gap="large")
    with left:
        show = view.assign(status=view["status"].map(label), role=view["role_id"].map(role_title),
                           found=view["found_at"].astype(str).str[:10])
        cols = ["candidate", "score", "status", "found"] + (["role"] if rid == "all" else [])
        ev = st.dataframe(
            show[cols], hide_index=True, width="stretch", height=520, on_select="rerun",
            selection_mode="single-row", key=f"cand_tbl_{rid}_{pick}_{search}_{by}",
            column_config={
                "candidate": st.column_config.TextColumn("Name", width=150),
                "score": st.column_config.ProgressColumn("Match", min_value=0, max_value=100, format="%d", width=95),
                "status": st.column_config.TextColumn("Status", width=105),
                "found": st.column_config.TextColumn("Shortlisted", width=95),
                "role": st.column_config.TextColumn("Role", width=140)})
        export_bar(export_frame(view), "candidates", "Candidates")
    sel = ev.selection.rows[0] if ev.selection.rows else 0
    c = view.iloc[sel]
    with right:
        steps = [("Shortlisted", c["found_at"]), ("Invite sent", c["invited_at"]), ("Connected", c["connected_at"]),
                 ("Job sent", c["messaged_at"]), ("Followed up", c["followed_up_at"]), ("Replied", c["replied_at"])]
        if c["status"] in ("applied", "not_interested", "no_response", "withdrawn"):
            steps.append((label(c["status"]), c["closed_at"]))
        tl = "".join(f"<div class='{'' if when(t) else 'off'}'>{s}<span>{when(t)}</span></div>" for s, t in steps)
        src = {"pool": "HireLoop's talent pool", "search": "LinkedIn search"}.get(c["source"], c["source"])
        score = int(c["score"] or 0)
        st.html(f"<div class='panel'><div class='who-head'><div class='av' style='background:{colour_for(c['candidate'])}'>"
                f"{initials(c['candidate'])}</div><div><div class='n'>{esc(c['candidate'])}</div>"
                f"<div class='h'>{esc(c['headline'])}</div></div><div style='margin-left:auto'>{pill(c['status'])}</div>"
                f"</div><div class='kv'><div class='k'>Match</div><div class='v'><b>{score}</b> / 100"
                f"<div class='bar'><div style='width:{score}%'></div></div></div>"
                f"<div class='k'>Why</div><div class='v'>{esc(c['reason'])}</div>"
                f"<div class='k'>Company</div><div class='v'>{esc(c['current_company'])}</div>"
                f"<div class='k'>Role</div><div class='v'>{esc(role_label(c['role_id']))}</div>"
                f"<div class='k'>Found in</div><div class='v'>{esc(src)}</div></div>"
                f"<div class='tl'>{tl}</div></div>")
        x, y = st.columns(2)
        if x.button("Open chat", icon=":material/forum:", width="stretch", key="cand_chat"):
            open_chat(c["role_id"], c["candidate"])
        if c["profile_url"]:
            y.link_button("LinkedIn", c["profile_url"], icon=":material/open_in_new:", width="stretch")


# ---------- conversations ----------
def conversations() -> None:
    msgs = pd.read_sql_query(
        "SELECT m.id, rc.role_id, c.name AS candidate, c.headline, c.profile_url, rc.status, m.direction, m.kind, "
        "m.text, m.sources_json, m.sent_at, m.classification FROM messages m "
        "JOIN role_candidates rc ON rc.id=m.role_candidate_id JOIN candidates c ON c.id=rc.candidate_id ORDER BY m.id",
        conn)
    st.html("<div class='ptitle'>Conversations</div>")
    if not len(msgs):
        st.info("No messages yet.")
        return
    last = msgs.groupby(["role_id", "candidate"]).tail(1).sort_values("sent_at", ascending=False)
    want = st.session_state.get("chat")
    left, right = st.columns([1, 2.1], gap="medium")
    with left:
        rid = st.selectbox("Role", ["all"] + [r["id"] for r in roles if r["id"] in set(msgs["role_id"])],
                           label_visibility="collapsed", key="convrole",
                           format_func=lambda x: "All roles" if x == "all" else role_label(x))
        q = st.text_input("Search", placeholder="Search chats", label_visibility="collapsed", key="convq",
                          icon=":material/search:")
        rows = last if rid == "all" else last[last["role_id"] == rid]
        if q:
            rows = rows[rows["candidate"].str.lower().str.contains(q.lower(), regex=False)]
        if want is None or not ((rows["role_id"] == want[0]) & (rows["candidate"] == want[1])).any():
            want = (rows.iloc[0]["role_id"], rows.iloc[0]["candidate"]) if len(rows) else None
        css = []
        with st.container(key="chatlist", height=600, border=False):
            for i, (_, m) in enumerate(rows.iterrows()):
                preview_ = ("You: " if m["direction"] == "out" else "") + str(m["text"]).replace("\n", " ")
                preview_ = preview_[:58] + ("…" if len(preview_) > 58 else "")
                key = f"chat_{i}"
                on = want == (m["role_id"], m["candidate"])
                css.append(f".st-key-{key} button::before {{content: '{initials(m['candidate'])}'; "
                           f"background: {colour_for(m['candidate'])};}}"
                           + (f".st-key-{key} button {{background: {SURFACE} !important;}}" if on else ""))
                stamp = pd.to_datetime(m["sent_at"]).strftime("%d %b")
                if st.button(f"**{m['candidate']}** · {stamp}  \n{preview_}", key=key, width="stretch"):
                    st.session_state["chat"] = (m["role_id"], m["candidate"])
                    st.rerun()
        st.html("<style>" + "".join(css) + "</style>")
    if want is None:
        right.info("No chats match.")
        return
    thread = msgs[(msgs["role_id"] == want[0]) & (msgs["candidate"] == want[1])]
    first = thread.iloc[-1]
    with right:
        with st.container(key="chatwin"):
            link = (f"<a href='{esc(first['profile_url'])}' target='_blank' style='color:{MUTED};font-size:.8rem;"
                    f"margin-left:10px'>LinkedIn ↗</a>" if first["profile_url"] else "")
            st.html(f"<div class='chathead'><div class='av' style='background:{colour_for(want[1])}'>"
                    f"{initials(want[1])}</div><div><div class='n'>{esc(want[1])}{link}</div>"
                    f"<div class='h'>{esc(role_label(want[0]))} · {esc(first['headline'])}</div></div>"
                    f"<div class='r'>{pill(first['status'])}</div></div>")
            with st.container(key="chatbody", height=520, border=False):
                day = None
                for _, m in thread.iterrows():
                    t = pd.to_datetime(m["sent_at"])
                    if t.date() != day:
                        day = t.date()
                        st.html(f"<div class='dayline'><span>{t:%a %d %b %Y}</span></div>")
                    out = m["direction"] == "out"
                    kind = KIND.get(m["kind"], m["kind"] or "") if out else ""
                    body = esc(m["text"]).replace("\n", "<br>")
                    st.html(f"<div class='msg {'out' if out else 'in'}'><div class='bubble'>"
                            + (f"<div class='kind'>{kind}</div>" if kind else "")
                            + f"{body}<div class='t'>{t:%H:%M}</div></div></div>")
                    if out and m["sources_json"]:
                        rec = json.loads(m["sources_json"])
                        with st.container(key=f"rcpt_{m['id']}"):
                            with st.popover("Receipt", icon=":material/receipt_long:"):
                                tm = rec.get("template") or {}
                                if tm.get("approved_by"):
                                    st.caption(f"Template approved by {tm['approved_by']} · "
                                               f"{tm['approved_at'][:16].replace('T', ' ')} · "
                                               f"{tm.get('wording') or 'wording unchanged'}")
                                st.dataframe(pd.DataFrame(rec["parts"]), hide_index=True, width="stretch")
                                for chk in rec["checks"]:
                                    st.markdown(f":material/check_circle: **{chk['check']}**: {chk['result']}")
            st.html("<div class='composer'>Sent by the agent · reply on LinkedIn for anything personal</div>")
        # open the chat at its newest message, like a chat app
        components.html(f"""<script>/* {want[0]} {want[1]} */
setTimeout(() => {{ const box = window.parent.document.querySelector('.st-key-chatbody');
  if (box) [box, ...box.querySelectorAll('*')].forEach(e => {{ if (e.scrollHeight > e.clientHeight + 4)
    e.scrollTop = e.scrollHeight; }}); }}, 250);</script>""", height=0)


# ---------- roles ----------
def preview(body: str) -> str:
    out = esc(body).replace("\n", "<br>")
    return re.sub(r"\{(\w+)\}", lambda m: f"<span class='ph'>{m.group(1).replace('_', ' ')}</span>", out)


def roles_page() -> None:
    st.html("<div class='ptitle'>Roles</div>")
    ids = [r["id"] for r in roles]
    rid = st.session_state.get("role_pick", ids[0])
    if rid not in ids:
        rid = ids[0]
    left, right = st.columns([1, 2.1], gap="medium")
    with left:
        css = []
        with st.container(key="rolelist", border=False):
            for i, r in enumerate(roles):
                ok = tpl.approved(conn, r["id"])
                c = counts(df_all[df_all["role_id"] == r["id"]])
                key = f"rolepick_{i}"
                bg, fg = CARD_COLOURS[i % 3][0], CARD_COLOURS[i % 3][1]
                css.append(f".st-key-{key} button::before {{content: '{initials(r['title'])}'; background: {bg}; "
                           f"color: {fg};}}" + (f".st-key-{key} button {{background: {SURFACE} !important;}}"
                                                if r["id"] == rid else ""))
                state = ROLE_STATUS.get(r["status"], r["status"]) if ok else "To approve"
                if st.button(f"**{r['title']}**  \n{role_info[r['id']]['client_name']} · {state} · "
                             f"{c['contacted']}/{r['target_count']}", key=key, width="stretch"):
                    st.session_state["role_pick"] = r["id"]
                    st.rerun()
        st.html("<style>" + "".join(css) + "</style>")

    r = next(x for x in roles if x["id"] == rid)
    role = role_info[rid]
    t = tpl.load_templates(conn, rid)
    ok = tpl.approved(conn, rid)
    c = counts(df_all[df_all["role_id"] == rid])
    with right:
        with st.container(border=True):
            h1, h2 = st.columns([2, 1.35], vertical_alignment="center")
            h1.html(f"<div style='color:{HEAD};font-weight:700;font-size:1.3rem'>{esc(r['title'])}</div>"
                    f"<div style='color:{MUTED};font-size:.85rem'>{esc(client_of(rid))} · "
                    f"{METHOD[role['apply_method']]} · {'Arabic' if role['language'] == 'ar' else 'English'}</div>")
            with h2:
                new = st.segmented_control("Status", list(ROLE_STATUS), default=r["status"],
                                           format_func=lambda s: ROLE_STATUS[s], key=f"rs{rid}",
                                           label_visibility="collapsed")
                if new and new != r["status"]:
                    conn.execute("UPDATE roles SET status=? WHERE id=?", (new, rid))
                    conn.commit()
                    st.rerun()
            nums = [(f"{c['contacted']}/{r['target_count']}", "Contacted"), (c["replied"], "Replied"),
                    (c["applied"], "Applied"), (pct(c["accepted"], c["invited"]), "Accepted")]
            for col, (v, lab) in zip(st.columns(4), nums):
                col.html(f"<div class='num' style='padding:12px 14px'><div class='v' style='font-size:1.5rem'>{v}"
                         f"</div><div class='l'>{lab}</div></div>")

            tabs = ["Messages"] + (["CV inbox"] if role["apply_method"] == "email" else [])
            parts = st.tabs(tabs)
            with parts[0]:
                x, y = st.columns([3, 1], vertical_alignment="center")
                if ok:
                    x.html(f"<span class='pill' style='color:#fff;background:{TEAL_STRONG}'>Approved</span>")
                else:
                    x.html(f"<span class='pill' style='color:{NAVY};background:{AMBER}'>Waiting for approval</span>")
                editing = y.toggle("Edit", key=f"edit{rid}", value=not ok)
                kinds = sorted(t.items(), key=lambda kv: tpl.KINDS.index(kv[0]))
                if not editing:
                    for kk, v in kinds:
                        st.html(f"<div class='tlabel'>{KIND.get(kk, kk)}</div>"
                                f"<div class='tbubble'>{preview(v['body'])}</div>")
                else:
                    edits = {kk: st.text_area(KIND.get(kk, kk), v["body"], key=f"{rid}{kk}", height=130,
                                              help="Words in {curly brackets} are filled in for each person.")
                             for kk, v in kinds}
                    if st.button("Approve messages", type="primary", key=f"ap{rid}", icon=":material/check:",
                                 disabled=ok and all(edits[kk] == t[kk]["body"] for kk in t)):
                        probs = tpl.approve(conn, rid, "dashboard", Clock().now(), edits)
                        if probs:
                            st.error("; ".join(probs))
                        else:
                            st.session_state.pop(f"edit{rid}", None)
                            st.rerun()
            if role["apply_method"] == "email":
                with parts[1]:
                    dfr = df_all[(df_all["role_id"] == rid) & ~df_all["status"].isin(
                        ["applied", "not_interested", "found", "skipped"])]
                    if len(dfr):
                        who = st.selectbox("CV received from", dfr["candidate"].tolist(), key=f"ma{rid}")
                        if st.button("Mark as applied", key=f"mab{rid}", type="primary"):
                            conn.execute("UPDATE role_candidates SET status='applied', closed_at=?, cv_ref='CV "
                                         "received by email' WHERE role_id=? AND candidate_id=(SELECT id FROM "
                                         "candidates WHERE name=?)", (Clock().now().isoformat(), rid, who))
                            conn.commit()
                            st.rerun()
                    else:
                        st.caption("Nobody waiting.")


# ---------- talent pool ----------
def pool_page() -> None:
    st.html("<div class='ptitle'>Talent pool</div>")
    cand = pd.read_sql_query(
        "SELECT c.id, c.name, c.headline, c.current_company, c.location, c.years_experience, c.skills, "
        "c.certifications, c.profile_url, c.last_seen_at FROM candidates c ORDER BY c.last_seen_at DESC", conn)
    links = pd.read_sql_query(
        "SELECT rc.candidate_id, rc.role_id, rc.score, rc.status, rc.source FROM role_candidates rc", conn)
    scr = pd.read_sql_query("SELECT s.linkedin_id, s.role_id, s.score FROM screened s", conn)
    ps = pool.stats(conn, cfg, datetime.now(CAIRO))
    k = st.columns(4)
    stat(k[0], ps["in_pool"], "Profiles in the pool")
    stat(k[1], ps["contacted_before"], "Contacted before")
    stat(k[2], ps["picked_from_pool"], "Picked from the pool")
    stat(k[3], f"{ps['retention_days']} days", "Kept for", f"{ps['forgotten']} removed on request")
    if not len(cand):
        st.info("The pool is empty.")
        return

    best = links.groupby("candidate_id").agg(best=("score", "max"), roles=("role_id", lambda s: ", ".join(
        sorted({role_title.get(x, x) for x in s}))), status=("status", "last"), times=("role_id", "count"))
    cand = cand.merge(best, left_on="id", right_index=True, how="left")
    cand["Contacted"] = cand["status"].map(lambda s: "Yes" if isinstance(s, str) and s not in ("found", "skipped")
                                           else "No")
    cand["seen"] = pd.to_datetime(cand["last_seen_at"], format="ISO8601", utc=True, errors="coerce")
    newest = cand["seen"].max()
    cand["age"] = (newest - cand["seen"]).dt.days
    refresh = cfg["talent_pool"]["refresh_after_days"]
    cand["Freshness"] = cand["age"].map(lambda d: "Fresh" if pd.notna(d) and d <= refresh else "Needs refresh")

    heading("Pool")
    a, b, c = st.columns([1.4, 1, 1])
    q = a.text_input("Search", placeholder="Search name, company, skill or certificate", key="pool_q",
                     label_visibility="collapsed", icon=":material/search:")
    contacted = b.segmented_control("Contacted", ["All", "Contacted", "Not yet"], default="All", key="pool_c",
                                    label_visibility="collapsed") or "All"
    fresh = c.segmented_control("Fresh", ["All", "Fresh", "Needs refresh"], default="All", key="pool_f",
                                label_visibility="collapsed") or "All"
    view = cand
    if q:
        blob = view[["name", "headline", "current_company", "skills", "certifications"]].fillna("").agg(" ".join, axis=1)
        view = view[blob.str.lower().str.contains(q.lower(), regex=False)]
    if contacted != "All":
        view = view[view["Contacted"] == ("Yes" if contacted == "Contacted" else "No")]
    if fresh != "All":
        view = view[view["Freshness"] == fresh]

    table = pd.DataFrame({
        "Name": view["name"], "Current job": view["headline"], "Company": view["current_company"],
        "Location": view["location"], "Years": view["years_experience"], "Best match": view["best"],
        "Roles": view["roles"].fillna("Screened only"), "Contacted": view["Contacted"], "Freshness": view["Freshness"],
        "Last read": view["last_seen_at"].astype(str).str[:10], "Skills": view["skills"],
        "LinkedIn": view["profile_url"]})
    st.dataframe(table, hide_index=True, width="stretch", height=480, column_config={
        "Name": st.column_config.TextColumn(width=150), "Current job": st.column_config.TextColumn(width=220),
        "Best match": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d", width=100),
        "LinkedIn": st.column_config.LinkColumn(display_text="Open")})
    st.caption(f"{len(table)} of {len(cand)} profiles")
    export_bar(table.rename(columns={"Best match": "Match", "Contacted": "Status"}).assign(Why=view["skills"].values),
               "talent-pool", "Talent pool")

    a, b = st.columns(2)
    main = "#7FA6CC" if DARK else NAVY
    with a, st.container(border=True):
        st.markdown("**Top companies in the pool**")
        top = cand["current_company"].fillna("Unknown").value_counts().head(8).reset_index()
        top.columns = ["company", "n"]
        ch = alt.Chart(top).mark_bar(cornerRadiusEnd=5, height=16, color=main).encode(
            y=alt.Y("company:N", sort="-x", title=None, axis=alt.Axis(labelLimit=200)),
            x=alt.X("n:Q", title=None, axis=alt.Axis(tickMinStep=1, format="d")),
            tooltip=["company", "n"])
        st.altair_chart(chart_cfg(ch, 250), width="stretch")
    with b, st.container(border=True):
        st.markdown("**Years of experience**")
        yrs = cand[["years_experience"]].dropna()
        ch = alt.Chart(yrs).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, color=TEAL).encode(
            x=alt.X("years_experience:Q", bin=alt.Bin(step=2), title="Years"),
            y=alt.Y("count():Q", title=None), tooltip=[alt.Tooltip("count():Q", title="People")])
        st.altair_chart(chart_cfg(ch, 250), width="stretch")


# ---------- layout ----------
if not roles:
    st.html("<div class='ptitle'>Welcome</div>")
    st.code("uv run python -m app.cli intake roles/senior_accountant.yaml", language="bash")
    if cfg["linkedin"]["adapter"] == "mock" and st.button("Load the demo", type="primary"):
        with st.spinner("Preparing the demo data…"):
            load_demo()
        st.rerun()
    st.stop()

PAGES = {
    "home": st.Page(home, title="Home", icon=":material/home:", default=True),
    "dashboard": st.Page(dashboard_page, title="Dashboard", icon=":material/insights:", url_path="dashboard"),
    "candidates": st.Page(candidates, title="Candidates", icon=":material/group:", url_path="candidates"),
    "conversations": st.Page(conversations, title="Conversations", icon=":material/forum:", url_path="conversations"),
    "roles": st.Page(roles_page, title="Roles", icon=":material/work:", url_path="roles"),
    "pool": st.Page(pool_page, title="Talent pool", icon=":material/database:", url_path="talent-pool"),
}
nav = st.navigation(list(PAGES.values()), position="hidden")

with st.container(key="topbar"):
    cols = st.columns([.7, 6.4, 1.0, .34], gap="small", vertical_alignment="center")
    cols[0].html(f"<img class='logo' src='app/static/{'logo-white.svg' if DARK else 'logo-navy.svg'}' alt='HireLoop'>")
    with cols[1], st.container(horizontal=True, gap=None, horizontal_alignment="center"):
        for slug, pg in PAGES.items():
            with st.container(key=f"nav_{slug}", width="content"):
                st.page_link(pg, label=pg.title + (f" ({len(flags)})" if slug == "home" and len(flags) else ""))
    with cols[2]:
        agent_popover()
    with cols[3]:
        theme_button()
active = next(s for s, p in PAGES.items() if p.url_path == nav.url_path)
st.html(f"<style>.st-key-nav_{active} [data-testid='stPageLink'] a, .st-key-nav_{active} [data-testid='stPageLink'] a:hover"
        f" {{background: {AMBER if DARK else NAVY} !important; filter: none;}}"
        f".st-key-nav_{active} [data-testid='stPageLink'] a:hover {{opacity: .92;}}"
        f".st-key-nav_{active} [data-testid='stPageLink'] a span, .st-key-nav_{active} [data-testid='stPageLink'] a p"
        f" {{color: {NAVY if DARK else '#fff'} !important;}}</style>")
limits_ring()
nav.run()
