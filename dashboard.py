"""Team dashboard: `streamlit run dashboard.py`.

Shows per-role metrics (invites, acceptance rate, reply rate, applications), every candidate's single
status, what needs a human, and the three controls the team has: approve templates, role status, kill switch.
"""
import json
from datetime import datetime

import pandas as pd
import streamlit as st

from app import pool
from app import templates as tpl
from app.clock import CAIRO, Clock
from app.config import load_config
from app.db import connect, get_setting, set_setting
from app.intake import load_role
from app.sheets import QUERY

st.set_page_config(page_title="Native recruiter agent", layout="wide")
cfg = load_config()
conn = connect(cfg["storage"]["db_path"])

st.title("Recruiter agent")
c1, c2 = st.columns([3, 1])
with c2:
    kill = st.toggle("Kill switch (stop all sending)", value=bool(get_setting(conn, "kill_switch", False)))
    if kill != bool(get_setting(conn, "kill_switch", False)):
        set_setting(conn, "kill_switch", kill)
        st.rerun()
    slow = get_setting(conn, f"slow:{cfg['linkedin']['account_id']}")
    if slow:
        st.warning(f"Adaptive safety: {slow}")
    paused = get_setting(conn, f"paused:{cfg['linkedin']['account_id']}")
    if paused:
        st.error(f"Account auto-paused: {paused}")
        if st.button("Clear pause"):
            set_setting(conn, f"paused:{cfg['linkedin']['account_id']}", None)
            st.rerun()
    st.caption(f"Adapter: {cfg['linkedin']['adapter']} · dry run: {cfg['linkedin']['dry_run']} · "
               f"allowlist mode: {cfg['linkedin']['allowlist_mode']}")

roles = conn.execute("SELECT id, title, status, target_count FROM roles ORDER BY created_at").fetchall()
if not roles:
    st.info("No roles yet. Run `python -m app.cli intake roles/senior_accountant.yaml`.")
    st.stop()

metrics = []
for r in roles:
    q = lambda sql: conn.execute(sql, (r["id"],)).fetchone()[0]  # noqa: E731
    inv = q("SELECT COUNT(*) FROM role_candidates WHERE role_id=? AND invited_at IS NOT NULL")
    acc = q("SELECT COUNT(*) FROM role_candidates WHERE role_id=? AND invited_at IS NOT NULL AND connected_at IS NOT NULL")
    pooled = q("SELECT COUNT(*) FROM role_candidates WHERE role_id=? AND source='pool'")
    msg = q("SELECT COUNT(*) FROM role_candidates WHERE role_id=? AND messaged_at IS NOT NULL")
    rep = q("SELECT COUNT(*) FROM role_candidates WHERE role_id=? AND replied_at IS NOT NULL")
    app = q("SELECT COUNT(*) FROM role_candidates WHERE role_id=? AND status='applied'")
    metrics.append({"role": r["id"], "title": r["title"], "status": r["status"], "target": r["target_count"],
                    "invites sent": inv, "acceptance rate": f"{acc / inv:.0%}" if inv else "-",
                    "reply rate": f"{rep / msg:.0%}" if msg else "-", "applications": app, "from talent pool": pooled})
with c1:
    st.subheader("Per role")
    st.dataframe(pd.DataFrame(metrics), hide_index=True, width='stretch')
    ps = pool.stats(conn, cfg, datetime.now(CAIRO))
    st.caption(f"Talent pool: {ps['in_pool']} screened profiles kept ({ps['fresh']} read in the last 30 days), "
               f"{ps['picked_from_pool']} picks came from the pool, {ps['forgotten']} people forgotten on request. "
               f"Profiles are deleted {ps['retention_days']} days after they were last read.")

st.subheader("Needs a human")
flags = pd.read_sql_query(
    "SELECT rc.role_id, c.name, rc.status, rc.human_note FROM role_candidates rc JOIN candidates c "
    "ON c.id=rc.candidate_id WHERE rc.needs_human=1", conn)
st.dataframe(flags, hide_index=True, width='stretch') if len(flags) else st.success("Nothing waiting.")

tabs = st.tabs([r["id"] for r in roles])
for tab, r in zip(tabs, roles):
    with tab:
        role = load_role(conn, r["id"])
        a, b = st.columns([1, 3])
        with a:
            new = st.selectbox("Role status", ["open", "on_hold", "filled"],
                               index=["open", "on_hold", "filled"].index(r["status"]), key=f"s{r['id']}")
            if new != r["status"]:
                conn.execute("UPDATE roles SET status=? WHERE id=?", (new, r["id"]))
                conn.commit()
                st.rerun()
            st.write(f"Apply via **{role['apply_method']}** · client "
                     f"{'named' if role['client_visible'] else 'confidential'} · {role['language']}")
        with b:
            t = tpl.load_templates(conn, r["id"])
            ok = tpl.approved(conn, r["id"])
            with st.expander("Message templates " + ("(approved)" if ok else "(waiting for approval)"), expanded=not ok):
                edits = {k: st.text_area(k, v["body"], key=f"{r['id']}{k}", height=150) for k, v in t.items()}
                if st.button("Approve these templates", key=f"ap{r['id']}", disabled=ok and
                             all(edits[k] == t[k]["body"] for k in t)):
                    probs = tpl.approve(conn, r["id"], "dashboard", Clock().now(), edits)
                    st.error("; ".join(probs)) if probs else st.rerun()
        df = pd.read_sql_query(QUERY.replace("ORDER BY", "WHERE rc.role_id=? ORDER BY"), conn, params=(r["id"],))
        st.bar_chart(df["status"].value_counts())
        st.dataframe(df[["candidate", "headline", "score", "reason", "status", "invited_at", "replied_at", "human_note"]],
                     hide_index=True, width='stretch')
        open_people = df[~df["status"].isin(["applied", "not_interested"])]["candidate"].tolist()
        if role["apply_method"] == "email" and open_people:
            c1, c2 = st.columns([3, 1])
            who = c1.selectbox("CV received by email from", open_people, key=f"ma{r['id']}")
            if c2.button("Mark applied", key=f"mab{r['id']}"):
                conn.execute("UPDATE role_candidates SET status='applied', closed_at=?, cv_ref='CV received by email' "
                             "WHERE role_id=? AND candidate_id=(SELECT id FROM candidates WHERE name=?)",
                             (Clock().now().isoformat(), r["id"], who))
                conn.commit()
                st.rerun()

        st.markdown("#### Message receipts")
        st.caption("Every message sent, with where each part came from and the checks it passed before sending.")
        msgs = pd.read_sql_query(
            "SELECT m.id, c.name AS candidate, m.kind, m.text, m.sources_json, m.sent_at FROM messages m "
            "JOIN role_candidates rc ON rc.id=m.role_candidate_id JOIN candidates c ON c.id=rc.candidate_id "
            "WHERE rc.role_id=? AND m.direction='out' ORDER BY m.id", conn, params=(r["id"],))
        if not len(msgs):
            st.info("No messages sent yet.")
        else:
            person = st.selectbox("Candidate", sorted(msgs["candidate"].unique()), key=f"rc{r['id']}")
            for _, m in msgs[msgs["candidate"] == person].iterrows():
                with st.expander(f"{m['kind']} · {m['sent_at'][:16]}"):
                    st.text(m["text"])
                    if m["sources_json"]:
                        rec = json.loads(m["sources_json"])
                        t = rec.get("template") or {}
                        if t.get("approved_by"):
                            st.caption(f"Template approved by {t['approved_by']} at {t['approved_at'][:16]}; {t.get('wording') or 'wording unchanged'}.")
                        st.dataframe(pd.DataFrame(rec["parts"]), hide_index=True, width='stretch')
                        for c in rec["checks"]:
                            st.markdown(f"✅ **{c['check']}**: {c['result']}")
