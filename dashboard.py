"""Team dashboard: `uv run streamlit run dashboard.py`.

Overview (headline numbers, one card per role, the hiring funnel, daily activity), every candidate with one
status, what needs a human, each conversation with its message receipts, and the team's controls: kill switch,
role status, template approval and "mark applied" for the email method.
"""
import html
import json
from datetime import datetime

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

st.set_page_config(page_title="Native recruiter agent", page_icon="🎯", layout="wide")
cfg = load_config()
conn = connect(cfg["storage"]["db_path"])
account = cfg["linkedin"]["account_id"]
guard = Guard(cfg, conn, Clock(), set(), cfg["linkedin"]["adapter"] == "mock")

# ---------- look ----------
INDIGO, PINK, INK, MUTED, LINE = "#4F46E5", "#DB2777", "#111827", "#6B7280", "#E5E7EB"
STATUS = {  # label, text colour, background
    "found": ("Shortlisted", "#374151", "#F3F4F6"), "invited": ("Invited", "#1D4ED8", "#DBEAFE"),
    "connected": ("Connected", "#0E7490", "#CFFAFE"), "messaged": ("Messaged", "#6D28D9", "#EDE9FE"),
    "followed_up": ("Followed up", "#B45309", "#FEF3C7"), "replied": ("Replied", "#0F766E", "#CCFBF1"),
    "applied": ("Applied", "#15803D", "#DCFCE7"), "not_interested": ("Not interested", "#B91C1C", "#FEE2E2"),
    "no_response": ("No response", "#6B7280", "#F3F4F6"), "withdrawn": ("Withdrawn", "#6B7280", "#F3F4F6"),
    "skipped": ("Skipped", "#9CA3AF", "#F9FAFB")}
ROLE_STATUS = {"open": ("Open", "#15803D", "#DCFCE7"), "on_hold": ("On hold", "#B45309", "#FEF3C7"),
               "filled": ("Filled", "#1D4ED8", "#DBEAFE")}
DOT = {"found": "⚪", "invited": "🔵", "connected": "🔵", "messaged": "🟣", "followed_up": "🟠", "replied": "🟢",
       "applied": "✅", "not_interested": "🔴", "no_response": "⚫", "withdrawn": "⚫", "skipped": "⚪"}
METHOD = {"link": "Native link", "email": "CV by email", "linkedin_cv": "CV in LinkedIn chat"}

st.markdown(f"""<style>
.block-container {{padding-top: 2rem; max-width: 1280px;}}
.hero {{background: linear-gradient(120deg, #4F46E5 0%, #7C3AED 60%, #DB2777 100%); color: white;
        border-radius: 18px; padding: 22px 28px; margin-bottom: 18px;}}
.hero h1 {{color: white; font-size: 1.9rem; margin: 0; padding: 0;}}
.hero p {{margin: 4px 0 0 0; opacity: .9;}}
.kpi {{background: white; border: 1px solid {LINE}; border-radius: 14px; padding: 14px 16px;
       box-shadow: 0 1px 2px rgba(16,24,40,.04);}}
.kpi .label {{color: {MUTED}; font-size: .78rem; text-transform: uppercase; letter-spacing: .04em;}}
.kpi .value {{color: {INK}; font-size: 1.9rem; font-weight: 700; line-height: 1.2;}}
.kpi .sub {{color: {MUTED}; font-size: .8rem;}}
.pill {{display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: .78rem; font-weight: 600;}}
.role {{background: white; border: 1px solid {LINE}; border-radius: 14px; padding: 16px 18px; margin-bottom: 12px;}}
.role h3 {{margin: 0 0 2px 0; padding: 0; font-size: 1.1rem; color: {INK};}}
.role .meta {{color: {MUTED}; font-size: .82rem; margin-bottom: 8px;}}
.bar {{background: #EEF2FF; border-radius: 999px; height: 8px; overflow: hidden; margin: 4px 0 12px 0;}}
.bar > div {{background: linear-gradient(90deg, #4F46E5, #7C3AED); height: 8px;}}
.stats {{display: flex; gap: 22px; flex-wrap: wrap;}}
.stats div {{font-size: .8rem; color: {MUTED};}}
.stats b {{display: block; font-size: 1.2rem; color: {INK};}}
.flag {{background: #FFFBEB; border: 1px solid #FDE68A; border-left: 5px solid #F59E0B; border-radius: 12px;
        padding: 12px 16px; margin-bottom: 8px;}}
.flag .who {{font-weight: 700; color: {INK};}}
.flag .why {{color: #92400E; font-size: .9rem; margin-top: 2px;}}
.flag .said {{color: {MUTED}; font-size: .85rem; font-style: italic; margin-top: 4px;}}
.side-status {{border-radius: 12px; padding: 10px 12px; font-weight: 600; margin-bottom: 8px;}}
</style>""", unsafe_allow_html=True)


def pill(status: str, table: dict = STATUS) -> str:
    label, fg, bg = table.get(status, (status, INK, "#F3F4F6"))
    return f"<span class='pill' style='color:{fg};background:{bg}'>{label}</span>"


def kpi(col, label: str, value, sub: str = "") -> None:
    col.markdown(f"<div class='kpi'><div class='label'>{label}</div><div class='value'>{value}</div>"
                 f"<div class='sub'>{sub}</div></div>", unsafe_allow_html=True)


def pct(a: int, b: int) -> str:
    return f"{a / b:.0%}" if b else "–"


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


# ---------- sidebar: agent state and the kill switch ----------
with st.sidebar:
    st.markdown("### 🎯 Recruiter agent")
    st.caption("Native · LinkedIn outreach")
    kill_now = bool(get_setting(conn, "kill_switch", False))
    paused = get_setting(conn, f"paused:{account}")
    slow = get_setting(conn, f"slow:{account}")
    if kill_now:
        state, colour = "⛔ Kill switch on: nothing is sent", ("#991B1B", "#FEE2E2")
    elif paused:
        state, colour = "⏸️ Auto-paused for safety", ("#92400E", "#FEF3C7")
    elif slow:
        state, colour = "🐢 Running slowly (adaptive safety)", ("#92400E", "#FEF3C7")
    elif guard.in_active_hours():
        state, colour = "🟢 Running: working hours", ("#166534", "#DCFCE7")
    else:
        state, colour = "🌙 Waiting for working hours", ("#3730A3", "#E0E7FF")
    st.markdown(f"<div class='side-status' style='color:{colour[0]};background:{colour[1]}'>{state}</div>",
                unsafe_allow_html=True)
    kill = st.toggle("Kill switch (stop all sending)", value=kill_now)
    if kill != kill_now:
        set_setting(conn, "kill_switch", kill)
        st.rerun()
    if paused:
        st.error(f"Paused: {paused}")
        if st.button("Clear pause", width="stretch"):
            set_setting(conn, f"paused:{account}", None)
            st.rerun()
    if slow:
        st.warning(f"Caps halved: {slow}")

    last_day = conn.execute("SELECT MAX(day) FROM action_log WHERE ok=1").fetchone()[0]
    st.markdown("#### Daily limits")
    st.caption(f"Usage on the last active day ({last_day or 'none yet'})")
    for action, label in (("invite", "Invitations"), ("message", "Messages"), ("profile_view", "Profile views")):
        used = guard.used(action, last_day) if last_day else 0
        cap = max(1, guard.cap(action))
        st.progress(min(1.0, used / cap), text=f"{label}: {used} / {cap}")
    st.caption(f"Sunday to Thursday, {cfg['pacing']['active_start']}–{cfg['pacing']['active_end']} Cairo · "
               f"{cfg['pacing']['min_gap_seconds']}–{cfg['pacing']['max_gap_seconds']} s between actions")
    st.divider()
    st.caption(f"LinkedIn: **{cfg['linkedin']['adapter']}** · dry run **{cfg['linkedin']['dry_run']}** · "
               f"allowlist **{cfg['linkedin']['allowlist_mode']}**")

# ---------- data ----------
roles = conn.execute("SELECT id, title, status, target_count FROM roles ORDER BY created_at").fetchall()
st.markdown("<div class='hero'><h1>Recruiter agent</h1><p>Finds, ranks and contacts candidates on LinkedIn every "
            "working day. The team approves the messages once per role.</p></div>", unsafe_allow_html=True)
if not roles:
    st.info("No roles yet. Run `uv run python -m app.cli intake roles/senior_accountant.yaml`, or the demo: "
            "`uv run python -m app.cli --offline simulate --fresh --days 12`.")
    st.stop()

df_all = pd.read_sql_query(QUERY.replace("SELECT rc.role_id,", "SELECT rc.role_id, rc.source,"), conn)


def counts(frame: pd.DataFrame) -> dict:
    return {"found": len(frame), "invited": int(frame["invited_at"].notna().sum()),
            "accepted": int((frame["invited_at"].notna() & frame["connected_at"].notna()).sum()),
            "connected": int(frame["connected_at"].notna().sum()), "messaged": int(frame["messaged_at"].notna().sum()),
            "replied": int(frame["replied_at"].notna().sum()), "applied": int((frame["status"] == "applied").sum()),
            "contacted": int((~frame["status"].isin(["found", "skipped"])).sum())}


tot = counts(df_all)
flags = df_all[df_all["needs_human"] == 1]
k = st.columns(6)
kpi(k[0], "Open roles", sum(r["status"] == "open" for r in roles), f"{len(roles)} in total")
kpi(k[1], "Contacted", tot["contacted"], f"{tot['found']} shortlisted")
kpi(k[2], "Acceptance", pct(tot["accepted"], tot["invited"]), f"{tot['accepted']} of {tot['invited']} invites")
kpi(k[3], "Reply rate", pct(tot["replied"], tot["messaged"]), f"{tot['replied']} of {tot['messaged']} messaged")
kpi(k[4], "Applications", tot["applied"], "applied or sent a CV")
kpi(k[5], "Needs a human", len(flags), "waiting for the team" if len(flags) else "all clear")
st.write("")

tab_over, tab_cand, tab_flags, tab_msgs, tab_set = st.tabs(
    ["📊 Overview", "👥 Candidates", f"🙋 Needs a human ({len(flags)})", "💬 Conversations", "⚙️ Roles & templates"])

# ---------- overview ----------
with tab_over:
    cols = st.columns(min(3, len(roles)))
    for i, r in enumerate(roles):
        role = load_role(conn, r["id"])
        c = counts(df_all[df_all["role_id"] == r["id"]])
        done = min(100, round(100 * c["contacted"] / max(1, r["target_count"])))
        approved = tpl.approved(conn, r["id"])
        client = role["client_name"] if role["client_visible"] else f"{role['client_name']} (confidential)"
        cols[i % len(cols)].markdown(
            f"<div class='role'><div style='float:right'>{pill(r['status'], ROLE_STATUS)}</div>"
            f"<h3>{esc(r['title'])}</h3><div class='meta'>{esc(client)}<br>{METHOD[role['apply_method']]} · "
            f"{role['language'].upper()} · {'✅ templates approved' if approved else '⚠️ templates waiting'}</div>"
            f"<div class='meta' style='margin:0'>Contacted {c['contacted']} of {r['target_count']}</div>"
            f"<div class='bar'><div style='width:{done}%'></div></div>"
            f"<div class='stats'><div><b>{c['invited']}</b>invited</div>"
            f"<div><b>{pct(c['accepted'], c['invited'])}</b>accepted</div>"
            f"<div><b>{pct(c['replied'], c['messaged'])}</b>replied</div>"
            f"<div><b>{c['applied']}</b>applied</div></div></div>", unsafe_allow_html=True)

    left, right = st.columns(2)
    with left:
        with st.container(border=True):
            st.markdown("##### Hiring funnel · all roles")
            stages = ["Shortlisted", "Connected", "Job message sent", "Replied", "Applied"]
            vals = [tot["found"], tot["connected"], tot["messaged"], tot["replied"], tot["applied"]]
            fdf = pd.DataFrame({"stage": stages, "people": vals})
            bars = alt.Chart(fdf).mark_bar(cornerRadiusEnd=6, color=INDIGO, height=26).encode(
                x=alt.X("people:Q", title=None, axis=alt.Axis(grid=False, labels=False, ticks=False, domain=False)),
                y=alt.Y("stage:N", sort=stages, title=None, axis=alt.Axis(labelFontSize=13, ticks=False, domain=False, labelLimit=200)),
                tooltip=["stage", "people"])
            text = bars.mark_text(align="left", dx=6, color=INK, fontSize=13, fontWeight="bold").encode(text="people:Q")
            st.altair_chart((bars + text).properties(height=240).configure_view(stroke=None), width="stretch")
            st.caption(f"Connected includes people already connected from the talent pool, who need no invite. "
                       f"{tot['accepted']} of {tot['invited']} invitations were accepted.")
    with right:
        with st.container(border=True):
            st.markdown("##### Daily activity")
            act = pd.read_sql_query("SELECT day, action, COUNT(*) AS n FROM action_log WHERE ok=1 AND action IN "
                                    "('invite','message') GROUP BY day, action ORDER BY day", conn)
            if len(act):
                act["action"] = act["action"].map({"invite": "Invitations", "message": "Messages"})
                act["day"] = pd.to_datetime(act["day"]).dt.strftime("%a %d %b")
                chart = alt.Chart(act).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
                    x=alt.X("day:N", title=None, sort=None, axis=alt.Axis(labelAngle=-40)),
                    y=alt.Y("n:Q", title=None, axis=alt.Axis(gridColor=LINE)), xOffset="action:N",
                    color=alt.Color("action:N", title=None, scale=alt.Scale(range=[INDIGO, PINK]),
                                    legend=alt.Legend(orient="top")),
                    tooltip=["day", "action", "n"])
                st.altair_chart(chart.properties(height=260).configure_view(stroke=None), width="stretch")
            else:
                st.info("No invitations or messages sent yet.")
    ps = pool.stats(conn, cfg, datetime.now(CAIRO))
    st.caption(f"🗂️ Talent pool: {ps['in_pool']} screened profiles kept, {ps['picked_from_pool']} picks came from the "
               f"pool, {ps['forgotten']} people forgotten on request. Profiles are deleted {ps['retention_days']} days "
               f"after they were last read.")

# ---------- candidates ----------
with tab_cand:
    a, b, c = st.columns([2, 3, 2])
    role_pick = a.selectbox("Role", ["All roles"] + [r["id"] for r in roles])
    present = [s for s in STATUS if s in set(df_all["status"])]
    status_pick = b.multiselect("Status", present, default=present, format_func=lambda s: STATUS[s][0])
    search = c.text_input("Search", placeholder="name, company, reason…")
    view = df_all if role_pick == "All roles" else df_all[df_all["role_id"] == role_pick]
    view = view[view["status"].isin(status_pick)]
    if search:
        blob = (view["candidate"].fillna("") + " " + view["headline"].fillna("") + " "
                + view["current_company"].fillna("") + " " + view["reason"].fillna("")).str.lower()
        view = view[blob.str.contains(search.lower(), regex=False)]
    show = view.assign(status=[f"{DOT.get(s, '')} {STATUS.get(s, (s,))[0]}" for s in view["status"]],
                       source=view["source"].map({"pool": "Talent pool", "search": "LinkedIn"}),
                       invited=view["invited_at"].str[:10], replied=view["replied_at"].str[:10])
    st.dataframe(
        show[["candidate", "headline", "current_company", "score", "status", "reason", "source", "invited", "replied",
              "role_id"]],
        hide_index=True, width="stretch", height=520,
        column_config={
            "candidate": st.column_config.TextColumn("Candidate", width="medium"),
            "headline": st.column_config.TextColumn("Headline", width="medium"),
            "current_company": "Company",
            "score": st.column_config.ProgressColumn("Match", min_value=0, max_value=100, format="%d"),
            "status": "Status", "reason": st.column_config.TextColumn("Why", width="large"),
            "source": "Found in", "invited": "Invited", "replied": "Replied", "role_id": "Role"})
    st.caption(f"{len(view)} candidates · Match = must-haves 60, nice-to-haves 30, target company 10; "
               f"60 or more are contacted.")

# ---------- needs a human ----------
with tab_flags:
    if not len(flags):
        st.success("Nothing is waiting for the team. 🎉")
    for _, f in flags.iterrows():
        said = conn.execute(
            "SELECT m.text FROM messages m JOIN role_candidates rc ON rc.id=m.role_candidate_id "
            "JOIN candidates c ON c.id=rc.candidate_id WHERE rc.role_id=? AND c.name=? AND m.direction='in' "
            "ORDER BY m.id DESC LIMIT 1", (f["role_id"], f["candidate"])).fetchone()
        x, y = st.columns([6, 1])
        x.markdown(f"<div class='flag'><div class='who'>{esc(f['candidate'])} · {esc(f['role_title'])} "
                   f"&nbsp;{pill(f['status'])}</div><div class='why'>⚠️ {esc(f['human_note'])}</div>"
                   + (f"<div class='said'>“{esc(said[0])}”</div>" if said else "") + "</div>", unsafe_allow_html=True)
        if y.button("Done", key=f"done{f['role_id']}{f['candidate']}", width="stretch"):
            conn.execute("UPDATE role_candidates SET needs_human=0 WHERE role_id=? AND candidate_id="
                         "(SELECT id FROM candidates WHERE name=?)", (f["role_id"], f["candidate"]))
            conn.commit()
            st.rerun()

# ---------- conversations and receipts ----------
with tab_msgs:
    msgs = pd.read_sql_query(
        "SELECT m.id, rc.role_id, c.name AS candidate, m.direction, m.kind, m.text, m.sources_json, m.sent_at, "
        "m.classification FROM messages m JOIN role_candidates rc ON rc.id=m.role_candidate_id "
        "JOIN candidates c ON c.id=rc.candidate_id ORDER BY m.id", conn)
    if not len(msgs):
        st.info("No messages yet.")
    else:
        a, b = st.columns(2)
        rp = a.selectbox("Role ", sorted(msgs["role_id"].unique()))
        people = sorted(msgs[msgs["role_id"] == rp]["candidate"].unique())
        who = b.selectbox("Candidate", people)
        st.caption("Every message the agent sent has a receipt: where each part came from and the checks it passed.")
        kinds = {"connection": "Connection note", "job": "Job message", "follow_up": "Follow-up", "answer": "Answer",
                 "reply": "Candidate reply"}
        for _, m in msgs[(msgs["role_id"] == rp) & (msgs["candidate"] == who)].iterrows():
            out = m["direction"] == "out"
            with st.chat_message("assistant" if out else "user",
                                 avatar=":material/smart_toy:" if out else ":material/person:"):
                st.caption(f"{kinds.get(m['kind'], m['kind'] or '')} · {m['sent_at'][:16].replace('T', ' ')}"
                           + (f" · read as: {m['classification']}" if pd.notna(m["classification"]) else ""))
                st.markdown(esc(m["text"]).replace("\n", "  \n"))
                if out and m["sources_json"]:
                    rec = json.loads(m["sources_json"])
                    with st.expander("🧾 Receipt: where every part came from"):
                        t = rec.get("template") or {}
                        if t.get("approved_by"):
                            st.caption(f"Template approved by {t['approved_by']} at {t['approved_at'][:16]}; "
                                       f"{t.get('wording') or 'wording unchanged'}.")
                        st.dataframe(pd.DataFrame(rec["parts"]), hide_index=True, width="stretch")
                        for chk in rec["checks"]:
                            st.markdown(f"✅ **{chk['check']}**: {chk['result']}")

# ---------- roles and templates ----------
with tab_set:
    rid = st.selectbox("Role  ", [r["id"] for r in roles])
    r = next(x for x in roles if x["id"] == rid)
    role = load_role(conn, rid)
    a, b = st.columns([1, 2])
    with a:
        with st.container(border=True):
            st.markdown(f"**{esc(r['title'])}** &nbsp;{pill(r['status'], ROLE_STATUS)}", unsafe_allow_html=True)
            st.caption(f"{METHOD[role['apply_method']]} · client "
                       f"{'named' if role['client_visible'] else 'confidential'} · {role['language'].upper()} · "
                       f"target {r['target_count']}")
            new = st.radio("Role status", ["open", "on_hold", "filled"], horizontal=True,
                           index=["open", "on_hold", "filled"].index(r["status"]),
                           format_func=lambda s: ROLE_STATUS[s][0], key=f"rs{rid}")
            if new != r["status"]:
                conn.execute("UPDATE roles SET status=? WHERE id=?", (new, rid))
                conn.commit()
                st.rerun()
            st.caption("Open = new candidates every working day. On hold or Filled = no new candidates.")
        if role["apply_method"] == "email":
            dfr = df_all[(df_all["role_id"] == rid) & ~df_all["status"].isin(["applied", "not_interested", "found",
                                                                                 "skipped"])]
            with st.container(border=True):
                st.markdown("**CV received by email**")
                if len(dfr):
                    who = st.selectbox("From", dfr["candidate"].tolist(), key=f"ma{rid}")
                    if st.button("Mark applied", width="stretch", key=f"mab{rid}"):
                        conn.execute("UPDATE role_candidates SET status='applied', closed_at=?, cv_ref='CV received by "
                                     "email' WHERE role_id=? AND candidate_id=(SELECT id FROM candidates WHERE name=?)",
                                     (Clock().now().isoformat(), rid, who))
                        conn.commit()
                        st.rerun()
                else:
                    st.caption("Nobody waiting.")
    with b:
        t = tpl.load_templates(conn, rid)
        ok = tpl.approved(conn, rid)
        with st.container(border=True):
            st.markdown("**Message templates** " + ("✅ approved" if ok else "⚠️ waiting for approval"))
            st.caption("The agent only fills the {placeholders}. {hook} is the one personal line, checked against "
                       "the candidate's profile.")
            names = {"connection": "Connection note", "job": "Job message", "follow_up": "Follow-up"}
            edits = {kk: st.text_area(names.get(kk, kk), v["body"], key=f"{rid}{kk}", height=140) for kk, v in sorted(t.items(), key=lambda kv: tpl.KINDS.index(kv[0]))}
            if st.button("Approve these templates", type="primary", key=f"ap{rid}",
                         disabled=ok and all(edits[kk] == t[kk]["body"] for kk in t)):
                probs = tpl.approve(conn, rid, "dashboard", Clock().now(), edits)
                st.error("; ".join(probs)) if probs else st.rerun()
