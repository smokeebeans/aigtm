"""Copy every table from an AIGTM SQLite database file into an (empty) Postgres database.
Usage: DATABASE_URL=postgresql://user:pass@127.0.0.1:5432/aigtm python scripts/migrate_sqlite_to_pg.py path/to/aigtm.db"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import compliance, db  # noqa: E402  (db reads DATABASE_URL)

assert db.IS_PG, "Set DATABASE_URL to the Postgres database"
import shutil, tempfile  # noqa: E402
local = os.path.join(tempfile.mkdtemp(), "source.db")  # SQLite cannot open files on read-only network mounts
shutil.copyfile(sys.argv[1], local)
src = sqlite3.connect(local)
src.row_factory = sqlite3.Row
db.init()
compliance.init()
tables = ["tenants", "users", "memberships", "records", "audit", "jobs", "usage", "consents", "sessions"]
existing = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
for t in tables:
    if t not in existing:
        continue
    rows = [dict(r) for r in src.execute("SELECT * FROM %s" % t)]
    if not rows:
        print(t, 0)
        continue
    if db.one("SELECT COUNT(*) AS n FROM %s" % t)["n"]:
        print(t, "already has rows: skipped")
        continue
    cols = list(rows[0].keys())
    sql = "INSERT INTO %s (%s) VALUES (%s)" % (t, ",".join(cols), ",".join("?" * len(cols)))
    for r in rows:
        db.execute(sql, tuple(r[c] for c in cols))
    print(t, len(rows))
print("done")
