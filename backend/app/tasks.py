"""Background jobs: nightly database backup and daily FX refresh. Runs in a daemon thread."""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta
from pathlib import Path

from . import fx, gas
from .config import get_settings
from .db import Connection, backup_database, connect, now_local, today

log = logging.getLogger(__name__)
_stop = threading.Event()


def _copy(src_conn: Connection, dest: Path) -> None:
    backup_database(src_conn, dest)


def backup_now(dest_dir: Path | None = None, which: str = "expenses") -> Path:
    """Consistent copy of a live database (safe while the app is running). which = 'expenses' or 'gas'."""
    s = get_settings()
    dest_dir = dest_dir or s.backup_dir
    dest_dir.mkdir(parents=True, exist_ok=True)
    src = connect() if which == "expenses" else gas.connect()
    suffix = ".db" if src.dialect.name == "sqlite" else ".dump"
    dest = dest_dir / f"{which}-{now_local():%Y-%m-%d_%H%M}{suffix}"
    try:
        _copy(src, dest)
    finally:
        src.close()
    prune(dest_dir, s.backup_keep, which)
    return dest


def prune(dest_dir: Path, keep: int, which: str = "expenses") -> None:
    # Pre-migration/restore safety copies are never pruned automatically.
    candidates = list(dest_dir.glob(f"{which}-*.db")) + list(dest_dir.glob(f"{which}-*.dump"))
    files = sorted(
        f for f in candidates
        if "premigrate" not in f.name and "prerestore" not in f.name
    )
    for f in files[:-keep] if keep > 0 else []:
        try:
            f.unlink()
        except OSError:
            pass


def export_csv_files() -> list[str]:
    """Write expenses.csv, income.csv and fuel.csv to exports/latest and to a dated folder (kept EXPORT_KEEP days).
    Point Synology Hyper Backup or Cloud Sync at the data folder to get them off the NAS."""
    from .importer import export_csv, export_income_csv
    import shutil

    s = get_settings()
    latest = s.exports_dir / "latest"
    dated = s.exports_dir / now_local().date().isoformat()
    for d in (latest, dated):
        d.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        files = {"expenses.csv": export_csv(conn), "income.csv": export_income_csv(conn)}
    finally:
        conn.close()
    gconn = gas.connect()
    try:
        gas.migrate(gconn)
        files["fuel.csv"] = gas.export_csv(gconn)
    finally:
        gconn.close()
    written = []
    for name, text in files.items():
        for d in (latest, dated):
            tmp = d / (name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(d / name)  # atomic: a sync tool never sees a half-written file
        written.append(str(latest / name))
    folders = sorted(p for p in s.exports_dir.iterdir() if p.is_dir() and p.name[:4].isdigit())
    for old in folders[:-s.export_keep] if s.export_keep > 0 else []:
        shutil.rmtree(old, ignore_errors=True)
    return written


def monthly_report(month: str | None = None, send: bool = True) -> str:
    """Save the report of `month` (default: last month) to reports/ and e-mail it if SMTP is set up."""
    from . import report
    from .stats import add_months

    month = month or add_months(today().isoformat()[:7], -1)
    conn = connect()
    try:
        path, text = report.save_report(conn, month)
    finally:
        conn.close()
    if send and report.email_configured():
        report.send_report(text, month)
        log.info("Monthly report %s e-mailed", month)
    return path


def refresh_fx() -> None:
    conn = connect()
    try:
        t = today()
        fx.prefetch_range(conn, t - timedelta(days=10), t)
        conn.commit()
    finally:
        conn.close()


def _loop() -> None:
    s = get_settings()
    last_backup_day = None
    last_fx_hour = None
    while not _stop.is_set():
        try:
            now = now_local()
            if now.hour == s.backup_hour and last_backup_day != now.date():
                last_backup_day = now.date()
                jobs = [("database backup", lambda: [backup_now(), backup_now(which="gas")]),
                        ("CSV export", export_csv_files)]
                if now.day == 1:
                    jobs.append(("monthly report", monthly_report))
                for label, job in jobs:  # each job on its own, so one failure doesn't stop the others
                    try:
                        log.info("Nightly %s: %s", label, job())
                    except Exception:
                        log.exception("Nightly %s failed", label)
            if last_fx_hour != (now.date(), now.hour // 6):  # every 6 hours
                refresh_fx()
                last_fx_hour = (now.date(), now.hour // 6)
        except Exception:
            log.exception("Background task failed")
        _stop.wait(300)


def start() -> None:
    if get_settings().background_tasks:
        threading.Thread(target=_loop, name="background", daemon=True).start()


def stop() -> None:
    _stop.set()
