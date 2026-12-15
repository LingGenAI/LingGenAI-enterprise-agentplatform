"""Seed the E2E organization with a non-privileged user alongside bootstrap admin."""

from control_plane import Database
from control_plane.rbac import create_user
from control_plane.security import hash_password

import os

db = Database(os.environ.get("EAP_DATABASE_PATH", ".e2e/control_plane.db"))
db.initialize()
with db.connect() as conn, conn:
    org_id = conn.execute("SELECT id FROM organizations WHERE name = 'Acme'").fetchone()[0]
    create_user(conn, org_id, "alice", password_hash=hash_password("alice123"))
print("seeded")
