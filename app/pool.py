"""HireLoop's talent pool: everyone the agent has already screened, kept for a limited time.

Before searching LinkedIn for a new role, the agent looks here first. A pooled profile costs no search and,
while it is fresh, no profile view, so the account's daily caps go further and people HireLoop already knows
are considered before strangers.

Rules (all in config.yaml under `talent_pool`):
- A profile stays in the pool for `retention_days` after it was last read from LinkedIn; `prune` deletes older
  ones with their history, unless they are in an open conversation right now.
- A pooled profile older than `refresh_after_days` is read again from LinkedIn before it is scored.
- Never offered: anyone in an open conversation for any role, anyone who said "not interested" to any client
  in the last `not_interested_block_days`, anyone whose invitation was withdrawn in the last 3 weeks, anyone
  who applied to a role in the last `rest_after_applied_days` (they are in that process), anyone the role already blocks (same client, same role), and anyone
  who asked to be forgotten.
- `forget` deletes a person everywhere and keeps only a one-way hash so they are never added again.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .db import OPEN_STATES, candidate_dict, id_hash


def settings(cfg: dict) -> dict:
    d = {"enabled": True, "retention_days": 365, "refresh_after_days": 30, "rest_after_applied_days": 21}
    d.update(cfg.get("talent_pool") or {})
    return d


def is_forgotten(conn, linkedin_id: str) -> bool:
    return conn.execute("SELECT 1 FROM do_not_contact WHERE id_hash=?", (id_hash(linkedin_id),)).fetchone() is not None


def candidates(conn, cfg: dict, now: datetime, role_id: str, skip_ids: set[int]) -> list[dict]:
    """Pooled profiles that may be considered for `role_id`. Each dict gets `_stale` (needs a refresh)."""
    s = settings(cfg)
    if not s["enabled"]:
        return []
    keep_since = (now - timedelta(days=s["retention_days"])).isoformat()
    fresh_since = (now - timedelta(days=s["refresh_after_days"])).isoformat()
    ni_since = (now - timedelta(days=cfg["workflow"]["not_interested_block_days"])).isoformat()
    reinvite_since = (now - timedelta(days=21)).isoformat()   # LinkedIn blocks re-inviting after a withdrawal
    rest_since = (now - timedelta(days=s["rest_after_applied_days"])).isoformat()
    open_states = ",".join(f"'{x}'" for x in sorted(OPEN_STATES))
    rows = conn.execute(
        f"""SELECT c.* FROM candidates c
            WHERE c.last_seen_at >= ?
              AND c.id NOT IN (SELECT candidate_id FROM role_candidates WHERE status IN ({open_states}))
              AND c.id NOT IN (SELECT candidate_id FROM role_candidates WHERE status='not_interested'
                               AND COALESCE(closed_at, replied_at) >= ?)
              AND c.id NOT IN (SELECT candidate_id FROM role_candidates WHERE status='withdrawn' AND closed_at >= ?)
              AND c.id NOT IN (SELECT candidate_id FROM role_candidates WHERE status='applied' AND closed_at >= ?)
              AND c.linkedin_id NOT IN (SELECT linkedin_id FROM screened WHERE role_id=?)
            ORDER BY c.last_seen_at DESC""", (keep_since, ni_since, reinvite_since, rest_since, role_id)).fetchall()
    out = []
    for r in rows:
        if r["id"] in skip_ids or is_forgotten(conn, r["linkedin_id"]):
            continue
        d = candidate_dict(r)
        d["_stale"] = (r["last_seen_at"] or "") < fresh_since
        for k in ("id", "linkedin_id", "last_seen_at"):
            d.pop(k, None)
        out.append(d)
    return out


def stats(conn, cfg: dict, now: datetime) -> dict:
    s = settings(cfg)
    keep_since = (now - timedelta(days=s["retention_days"])).isoformat()
    fresh_since = (now - timedelta(days=s["refresh_after_days"])).isoformat()
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    return {
        "in_pool": q("SELECT COUNT(*) FROM candidates WHERE last_seen_at >= ?", keep_since),
        "fresh": q("SELECT COUNT(*) FROM candidates WHERE last_seen_at >= ?", fresh_since),
        "contacted_before": q("SELECT COUNT(DISTINCT candidate_id) FROM role_candidates WHERE status NOT IN ('found','skipped')"),
        "picked_from_pool": q("SELECT COUNT(*) FROM role_candidates WHERE source='pool'"),
        "forgotten": q("SELECT COUNT(*) FROM do_not_contact"),
        "retention_days": s["retention_days"],
    }


def _delete(conn, candidate_id: int, linkedin_id: str) -> None:
    conn.execute("DELETE FROM messages WHERE role_candidate_id IN "
                 "(SELECT id FROM role_candidates WHERE candidate_id=?)", (candidate_id,))
    conn.execute("DELETE FROM role_candidates WHERE candidate_id=?", (candidate_id,))
    conn.execute("DELETE FROM screened WHERE linkedin_id=?", (linkedin_id,))
    conn.execute("DELETE FROM candidates WHERE id=?", (candidate_id,))


def prune(conn, cfg: dict, now: datetime) -> int:
    """Delete profiles not read from LinkedIn within the retention period, unless in an open conversation."""
    keep_since = (now - timedelta(days=settings(cfg)["retention_days"])).isoformat()
    open_states = ",".join(f"'{x}'" for x in sorted(OPEN_STATES))
    rows = conn.execute(
        f"""SELECT id, linkedin_id FROM candidates WHERE COALESCE(last_seen_at, '') < ?
            AND id NOT IN (SELECT candidate_id FROM role_candidates WHERE status IN ({open_states}))""",
        (keep_since,)).fetchall()
    for r in rows:
        _delete(conn, r["id"], r["linkedin_id"])
    conn.commit()
    return len(rows)


def forget(conn, person: str, now: datetime, reason: str = "asked to be forgotten") -> str | None:
    """Delete one person everywhere (profile, statuses, messages, screening) and block them for good.
    `person` is a LinkedIn id or a full name. Returns the name deleted, or None if not found."""
    row = conn.execute("SELECT id, linkedin_id, name FROM candidates WHERE linkedin_id=? OR lower(name)=lower(?)",
                       (person, person)).fetchone()
    if not row and " " in person.strip():
        return None                   # a name we do not know: nothing to delete or block
    linkedin_id = row["linkedin_id"] if row else person
    conn.execute("INSERT OR IGNORE INTO do_not_contact(id_hash, added_at, reason) VALUES(?,?,?)",
                 (id_hash(linkedin_id), now.isoformat(), reason))
    if row:
        _delete(conn, row["id"], row["linkedin_id"])
    conn.commit()
    return row["name"] if row else None
