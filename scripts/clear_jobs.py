"""Delete all jobs and every row keyed to a job id, after backing up the database.

Preserves companies, profile, CVs, reject rules, search configs and scrape logs.

Usage:
    python scripts/clear_jobs.py [--yes]
"""

import argparse
import os
import sqlite3
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import DATABASE_PATH  # noqa: E402

# Order matters: children before jobs.
TARGET_TABLES = [
    "interviews",
    "manual_overrides",
    "notifications",
    "tailored_cvs",
    "reject_audit_log",
    "jobs",
]


def backup(db_path: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = f"{db_path}.backup-{stamp}"
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(dest)
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def counts(conn: sqlite3.Connection) -> dict:
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TARGET_TABLES}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    args = parser.parse_args()

    db_path = DATABASE_PATH
    if not os.path.exists(db_path):
        print(f"ERROR: database not found at {db_path}", file=sys.stderr)
        return 1

    size_before = os.path.getsize(db_path)

    try:
        backup_path = backup(db_path)
    except Exception as exc:  # noqa: BLE001 - abort on any backup failure
        print(f"ERROR: backup failed, nothing deleted: {exc}", file=sys.stderr)
        return 1
    print(f"Backup written to {backup_path} ({os.path.getsize(backup_path):,} bytes)")

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys=ON")
    before = counts(conn)
    print("\nRows to delete:")
    for table, n in before.items():
        print(f"  {table:<20} {n:>7,}")

    if not args.yes:
        answer = input("\nDelete these rows? This cannot be undone except from the backup. [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("Aborted, nothing deleted.")
            conn.close()
            return 1

    deleted = {}
    with conn:
        for table in TARGET_TABLES:
            deleted[table] = conn.execute(f"DELETE FROM {table}").rowcount
        conn.execute("DELETE FROM sqlite_sequence WHERE name = 'jobs'")

    conn.isolation_level = None
    conn.execute("VACUUM")
    conn.close()

    size_after = os.path.getsize(db_path)
    print("\nDeleted:")
    for table, n in deleted.items():
        print(f"  {table:<20} {n:>7,}")
    print(f"\nDatabase {size_before:,} -> {size_after:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
