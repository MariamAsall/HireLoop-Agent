import sqlite3, pytest
from app.db import connect, upsert_candidate, set_setting, get_setting

def test_no_duplicate_person_per_role(tmp_path):
    conn = connect(str(tmp_path / "t.db"))
    conn.execute("INSERT INTO clients(name) VALUES('Acme')")
    conn.execute("INSERT INTO roles(id, client_id, title, jd_text, must_haves, nice_to_haves, target_companies,"
                 " exclusions, target_count, apply_method, client_visible, status, created_at)"
                 " VALUES('r1',1,'Senior Accountant','jd','[]','[]','[]','[]',40,'link',0,'open','now')")
    cid = upsert_candidate(conn, {"public_id": "mariam-fathy", "name": "Mariam Fathy"})
    assert upsert_candidate(conn, {"public_id": "mariam-fathy", "name": "Mariam F."}) == cid
    conn.execute("INSERT INTO role_candidates(role_id, candidate_id, status) VALUES('r1', ?, 'found')", (cid,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO role_candidates(role_id, candidate_id, status) VALUES('r1', ?, 'found')", (cid,))

def test_settings_round_trip(tmp_path):
    conn = connect(str(tmp_path / "t.db"))
    set_setting(conn, "kill_switch", True)
    assert get_setting(conn, "kill_switch") is True

def test_old_database_gets_the_talent_pool_columns(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE candidates (id INTEGER PRIMARY KEY, linkedin_id TEXT UNIQUE NOT NULL, provider_id TEXT, "
                "name TEXT, headline TEXT, location TEXT, current_company TEXT, industry TEXT, years_experience INTEGER, "
                "education TEXT, skills TEXT, certifications TEXT, experience TEXT, profile_url TEXT)")
    old.commit(); old.close()
    conn = connect(str(path))
    assert "last_seen_at" in {r[1] for r in conn.execute("PRAGMA table_info(candidates)")}
    assert "source" in {r[1] for r in conn.execute("PRAGMA table_info(role_candidates)")}
