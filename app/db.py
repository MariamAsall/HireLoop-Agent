"""SQLite store. One row per person per role carries that person's single status."""
from __future__ import annotations
import hashlib, json, sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
  id INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL,
  sister_companies TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS roles (
  id TEXT PRIMARY KEY,
  client_id INTEGER NOT NULL REFERENCES clients(id),
  title TEXT NOT NULL,
  jd_text TEXT NOT NULL,
  search_profile TEXT,
  must_haves TEXT NOT NULL,
  nice_to_haves TEXT NOT NULL,
  target_companies TEXT NOT NULL,
  exclusions TEXT NOT NULL,
  target_count INTEGER NOT NULL,
  apply_method TEXT NOT NULL CHECK (apply_method IN ('link','email','linkedin_cv')),
  apply_value TEXT,
  client_visible INTEGER NOT NULL,
  language TEXT NOT NULL DEFAULT 'en',
  translations TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL CHECK (status IN ('open','on_hold','filled')),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS templates (
  role_id TEXT NOT NULL REFERENCES roles(id),
  kind TEXT NOT NULL CHECK (kind IN ('connection','job','follow_up')),
  body TEXT NOT NULL,
  approved_at TEXT,
  approved_by TEXT,
  PRIMARY KEY (role_id, kind)
);
CREATE TABLE IF NOT EXISTS candidates (
  id INTEGER PRIMARY KEY,
  linkedin_id TEXT UNIQUE NOT NULL,
  provider_id TEXT,
  name TEXT, headline TEXT, location TEXT, current_company TEXT, industry TEXT,
  years_experience INTEGER, education TEXT, skills TEXT, certifications TEXT,
  experience TEXT, profile_url TEXT,
  last_seen_at TEXT                     -- last time the profile was read from LinkedIn (talent pool freshness)
);
CREATE TABLE IF NOT EXISTS role_candidates (
  id INTEGER PRIMARY KEY,
  role_id TEXT NOT NULL REFERENCES roles(id),
  candidate_id INTEGER NOT NULL REFERENCES candidates(id),
  score INTEGER, reason TEXT, hook TEXT, unknowns INTEGER DEFAULT 0,
  status TEXT NOT NULL,
  found_at TEXT, invited_at TEXT, connected_at TEXT, messaged_at TEXT,
  followed_up_at TEXT, replied_at TEXT, closed_at TEXT,
  chat_id TEXT, invitation_id TEXT, cv_ref TEXT,
  needs_human INTEGER DEFAULT 0, human_note TEXT,
  pending_reply TEXT,
  source TEXT DEFAULT 'search',         -- search = found on LinkedIn now, pool = HireLoop's own talent pool
  UNIQUE (role_id, candidate_id)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  role_candidate_id INTEGER REFERENCES role_candidates(id),
  direction TEXT NOT NULL CHECK (direction IN ('out','in')),
  kind TEXT,
  text TEXT NOT NULL,
  classification TEXT,
  sources_json TEXT,
  sent_at TEXT NOT NULL,
  external_id TEXT
);
CREATE TABLE IF NOT EXISTS action_log (
  id INTEGER PRIMARY KEY,
  account_id TEXT NOT NULL,
  action TEXT NOT NULL,
  day TEXT NOT NULL,
  at TEXT NOT NULL,
  ok INTEGER NOT NULL DEFAULT 1,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS screened (
  role_id TEXT NOT NULL, linkedin_id TEXT NOT NULL, score INTEGER, screened_at TEXT NOT NULL,
  PRIMARY KEY (role_id, linkedin_id)
);
CREATE TABLE IF NOT EXISTS do_not_contact (
  id_hash TEXT PRIMARY KEY, added_at TEXT NOT NULL, reason TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS idx_action_day ON action_log(account_id, action, day);
CREATE INDEX IF NOT EXISTS idx_rc_status ON role_candidates(role_id, status);
"""

STATUSES = ["found", "invited", "connected", "messaged", "followed_up", "replied", "applied"]
END_STATES = {"applied", "not_interested", "no_response", "withdrawn", "skipped"}
OPEN_STATES = {"found", "invited", "connected", "messaged", "followed_up", "replied"}

def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn) -> None:
    """Add columns that newer features need to a database made by an older version."""
    for table, col, decl in [("candidates", "last_seen_at", "TEXT"),
                             ("role_candidates", "source", "TEXT DEFAULT 'search'")]:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    conn.commit()


def id_hash(linkedin_id: str) -> str:
    """People who asked to be forgotten are kept only as this one-way hash, so they are never added again."""
    return hashlib.sha256(linkedin_id.strip().lower().encode()).hexdigest()

def get_setting(conn, key: str, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default

def set_setting(conn, key: str, value) -> None:
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value)))
    conn.commit()

def upsert_candidate(conn, p: dict, seen_at: str | None = None) -> int:
    """Insert or update a profile. `seen_at` is set when the data was just read from LinkedIn."""
    conn.execute(
        """INSERT INTO candidates(linkedin_id, provider_id, name, headline, location, current_company, industry,
             years_experience, education, skills, certifications, experience, profile_url, last_seen_at)
           VALUES(:public_id,:provider_id,:name,:headline,:location,:current_company,:industry,
             :years_experience,:education,:skills,:certifications,:experience,:profile_url,:seen_at)
           ON CONFLICT(linkedin_id) DO UPDATE SET provider_id=excluded.provider_id, name=excluded.name,
             headline=excluded.headline, location=excluded.location, current_company=excluded.current_company,
             industry=excluded.industry, years_experience=excluded.years_experience, education=excluded.education,
             skills=excluded.skills, certifications=excluded.certifications, experience=excluded.experience,
             profile_url=excluded.profile_url,
             last_seen_at=COALESCE(excluded.last_seen_at, candidates.last_seen_at)""",
        {"public_id": p["public_id"], "provider_id": p.get("provider_id"), "name": p.get("name"),
         "headline": p.get("headline"), "location": p.get("location"),
         "current_company": p.get("current_company"), "industry": p.get("industry"),
         "years_experience": p.get("years_experience"), "education": p.get("education"),
         "skills": json.dumps(p.get("skills") or []), "certifications": json.dumps(p.get("certifications") or []),
         "experience": json.dumps(p.get("experience") or []), "profile_url": p.get("profile_url"), "seen_at": seen_at})
    return conn.execute("SELECT id FROM candidates WHERE linkedin_id=?", (p["public_id"],)).fetchone()["id"]

def candidate_dict(row) -> dict:
    d = dict(row)
    for k in ("skills", "certifications", "experience"):
        d[k] = json.loads(d[k]) if d.get(k) else []
    d["public_id"] = d["linkedin_id"]
    return d