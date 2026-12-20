"""Step 9: the tracking sheet. Always writes a CSV; also pushes to Google Sheets when enabled."""
from __future__ import annotations

import csv
from pathlib import Path

COLUMNS = ["role_id", "role_title", "candidate", "headline", "current_company", "profile_url", "score", "reason",
           "status", "invited_at", "connected_at", "messaged_at", "followed_up_at", "replied_at", "needs_human",
           "human_note", "cv_ref"]

QUERY = """SELECT rc.role_id, r.title AS role_title, c.name AS candidate, c.headline, c.current_company, c.profile_url,
  rc.score, rc.reason, rc.status, rc.invited_at, rc.connected_at, rc.messaged_at, rc.followed_up_at, rc.replied_at,
  rc.needs_human, rc.human_note, rc.cv_ref
  FROM role_candidates rc JOIN roles r ON r.id=rc.role_id JOIN candidates c ON c.id=rc.candidate_id
  ORDER BY rc.role_id, rc.score DESC"""


def rows(conn) -> list[list]:
    return [[r[k] if r[k] is not None else "" for k in COLUMNS] for r in conn.execute(QUERY)]


def export(cfg: dict, conn) -> list[str]:
    out = []
    data = rows(conn)
    d = Path(cfg["storage"]["export_dir"])
    d.mkdir(parents=True, exist_ok=True)
    path = d / "tracking.csv"
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows(data)
    out.append(f"wrote {len(data)} rows to {path}")
    s = cfg["sheets"]
    if s["enabled"]:
        try:
            import gspread
            gc = gspread.service_account(filename=s["credentials_file"])
            ws = gc.open_by_key(s["spreadsheet_id"]).sheet1
            ws.clear()
            ws.update([COLUMNS] + data, "A1")
            out.append(f"pushed {len(data)} rows to Google Sheet {s['spreadsheet_id']}")
        except Exception as e:   # a missing key or no network must never stop the daily run; the CSV is written
            out.append(f"Google Sheet not updated ({type(e).__name__}: {e}); the CSV above is up to date")
    return out
