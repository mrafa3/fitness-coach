"""Combine two runs from the same day into one, e.g. a long run done in two stints.

  .venv/bin/python merge_runs.py

The combined run has the first stint's start, the total distance and the total time. Both
stints are excluded (as with exclude.py) so Health Auto Export re-sending them never brings
them back, and the combined run has its own ID, so no send overwrites it.

To undo: .venv/bin/python exclude.py --restore for each stint, then exclude the combined run
with .venv/bin/python exclude.py (it's listed with source "merged").
"""
import hashlib
import sqlite3
import sys
from datetime import date, datetime, timedelta

from db import DB_PATH, HOME, connect
from exclude import _ask, _describe, _refresh


def _pick_two(rows):
    for i, r in enumerate(rows, 1):
        print(f"  {i:>2}. {_describe(r)}")
    choice = _ask("\nWhich two make up the run? (two numbers, e.g. 1 2, or Enter to cancel): ")
    if not choice:
        sys.exit("Nothing changed.")
    parts = choice.replace(",", " ").split()
    if len(parts) != 2 or not all(p.isascii() and p.isdigit() and 1 <= int(p) <= len(rows) for p in parts) \
            or parts[0] == parts[1]:
        sys.exit("Need two different numbers from the list; nothing changed.")
    return sorted((rows[int(p) - 1] for p in parts), key=lambda r: r["started_at"])


def _backup() -> None:
    bak = HOME / f"workout.db.before-merge-{datetime.now():%Y%m%d-%H%M%S}"
    src, dst = sqlite3.connect(DB_PATH, timeout=30), sqlite3.connect(bak)
    src.backup(dst)
    src.close()
    dst.close()
    bak.chmod(0o600)
    print(f"Backup saved: {bak}")


def main() -> None:
    conn = connect()
    since = (date.today() - timedelta(days=7)).isoformat()
    rows = conn.execute("SELECT * FROM activities WHERE kind='run' AND started_at >= ? ORDER BY started_at DESC",
                        (since,)).fetchall()
    if len(rows) < 2:
        sys.exit("Fewer than two runs in the last 7 days; nothing to combine.")
    print("Runs from the last 7 days:\n")
    a, b = _pick_two(rows)
    if a["started_at"][:10] != b["started_at"][:10]:
        sys.exit("Those are on different days; nothing changed.")

    def total(col):
        vals = [r[col] for r in (a, b)]
        return None if any(v is None for v in vals) else sum(vals)

    distance, moving, elapsed = total("distance_m"), total("moving_time_s"), total("elapsed_time_s")
    if not distance or not moving:
        sys.exit("One of them has no distance or time recorded; nothing changed.")
    speed = round(distance / 1609.344 / (moving / 3600), 2)
    energy = total("energy_kcal")
    pace = 60 / speed
    print(f"\nCombined: {distance / 1609.344:.2f} mi in {moving / 60:.0f} min "
          f"({int(pace)}:{round(pace % 1 * 60):02d}/mi, {speed} mph), starting {a['started_at'][11:16]}.")
    if _ask("Save it and exclude the two stints? [y/N] ").lower() != "y":
        sys.exit("Nothing changed.")

    _backup()
    # "w-" prefix so db.connect's old-ID cleanup leaves it alone; Health Auto Export never sends this ID
    mid = "w-merged-" + hashlib.sha1(f"{a['id']}|{b['id']}".encode()).hexdigest()[:24]
    now = datetime.now().isoformat(timespec="seconds")
    with conn:
        conn.execute("""INSERT OR REPLACE INTO activities (id, started_at, sport_type, kind, distance_m,
                            moving_time_s, elapsed_time_s, source, avg_speed_mph, trainer, energy_kcal, updated_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (mid, a["started_at"], a["sport_type"], "run", distance, moving, elapsed, "merged",
                      speed, a["trainer"], energy, now))
        for r in (a, b):
            conn.execute("INSERT OR REPLACE INTO excluded_workouts VALUES (?,?,?,?,?)",
                         (r["id"], r["started_at"], r["sport_type"], f"merged into {mid}", now))
            conn.execute("DELETE FROM activities WHERE id=?", (r["id"],))
    print("Combined.")
    _refresh(conn, a["started_at"])


if __name__ == "__main__":
    main()
