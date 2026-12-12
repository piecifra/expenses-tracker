"""Shop page, forecast, alerts, savings goals, monthly report and CSV exports."""
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from . import currencies, insights, report, tasks
from .config import get_settings
from .db import Connection, get_db, today, touch
from .models import AlertDismiss, ContributionIn, GoalIn
from .routes_misc import _ccy, cached
from .stats import add_months

router = APIRouter(prefix="/api")


@router.get("/stats/shop")
def stats_shop(request: Request, name: str, ccy: str | None = None, conn: Connection = Depends(get_db)):
    return cached(request, conn, lambda: insights.shop_summary(conn, name, _ccy(conn, ccy)))


@router.get("/stats/forecast")
def stats_forecast(request: Request, ccy: str | None = None, conn: Connection = Depends(get_db)):
    return cached(request, conn, lambda: insights.forecast(conn, _ccy(conn, ccy)))


# ------------------------------------------------------------------ alerts
@router.get("/alerts")
def get_alerts(request: Request, ccy: str | None = None, conn: Connection = Depends(get_db)):
    return cached(request, conn, lambda: insights.alerts(conn, _ccy(conn, ccy)))


@router.post("/alerts/dismiss")
def dismiss_alert(body: AlertDismiss, conn: Connection = Depends(get_db)):
    insights.dismiss(conn, body.key)
    touch(conn)
    conn.commit()
    return {"ok": True}


@router.post("/alerts/reset")
def reset_alerts(conn: Connection = Depends(get_db)):
    conn.execute("DELETE FROM settings WHERE key = 'dismissed_alerts'")
    touch(conn)
    conn.commit()
    return {"ok": True}


# ------------------------------------------------------------------ goals
@router.get("/goals")
def list_goals(ccy: str | None = None, conn: Connection = Depends(get_db)):
    return insights.goals_summary(conn, _ccy(conn, ccy))


def _goal_values(conn, body: GoalIn, previous_currency: str | None = None) -> dict:
    currency = (currencies.normalise(body.currency) or currencies.normalise(previous_currency)
                or currencies.get_config(conn)["primary"])
    if currency != previous_currency:
        try:
            currency = currencies.require_enabled(conn, currency)
        except currencies.CurrencyConfigError as exc:
            raise HTTPException(422, str(exc))
    return {"name": body.name.strip(), "target": body.target, "currency": currency,
            "target_date": body.target_date.isoformat() if body.target_date else None,
            "notes": (body.notes or "").strip() or None, "archived": int(body.archived)}


@router.post("/goals", status_code=201)
def create_goal(body: GoalIn, conn: Connection = Depends(get_db)):
    v = _goal_values(conn, body)
    new_id = conn.insert("goals", v)
    touch(conn)
    conn.commit()
    return {"id": new_id}


@router.put("/goals/{gid}")
def update_goal(gid: int, body: GoalIn, conn: Connection = Depends(get_db)):
    old = conn.execute("SELECT currency FROM goals WHERE id = ?", (gid,)).fetchone()
    if not old:
        raise HTTPException(404, "Goal not found")
    v = _goal_values(conn, body, previous_currency=old["currency"])
    if not conn.execute(f"UPDATE goals SET {', '.join(f'{k} = ?' for k in v)} WHERE id = ?", list(v.values()) + [gid]).rowcount:
        raise HTTPException(404, "Goal not found")
    touch(conn)
    conn.commit()
    return {"ok": True}


@router.delete("/goals/{gid}", status_code=204)
def delete_goal(gid: int, conn: Connection = Depends(get_db)):
    if not conn.execute("DELETE FROM goals WHERE id = ?", (gid,)).rowcount:
        raise HTTPException(404, "Goal not found")
    touch(conn)
    conn.commit()


@router.post("/goals/{gid}/contributions", status_code=201)
def add_contribution(gid: int, body: ContributionIn, conn: Connection = Depends(get_db)):
    if not conn.execute("SELECT 1 FROM goals WHERE id = ?", (gid,)).fetchone():
        raise HTTPException(404, "Goal not found")
    new_id = conn.insert("goal_contributions", {
        "goal_id": gid, "date": body.date.isoformat(), "amount": body.amount,
    })
    touch(conn)
    conn.commit()
    return {"id": new_id}


@router.delete("/goals/{gid}/contributions/{cid}", status_code=204)
def delete_contribution(gid: int, cid: int, conn: Connection = Depends(get_db)):
    if not conn.execute("DELETE FROM goal_contributions WHERE id = ? AND goal_id = ?", (cid, gid)).rowcount:
        raise HTTPException(404, "Not found")
    touch(conn)
    conn.commit()


# ------------------------------------------------------------------ monthly report
MONTH = re.compile(r"^\d{4}-\d{2}$")


def _report_month(month: str | None) -> str:
    if month and not MONTH.match(month):
        raise HTTPException(422, "month must look like YYYY-MM")
    return month or add_months(today().isoformat()[:7], -1)


@router.get("/report", response_class=HTMLResponse)
def get_report(month: str | None = None, ccy: str | None = None, conn: Connection = Depends(get_db)):
    return HTMLResponse(report.build_report(conn, _report_month(month), _ccy(conn, ccy)),
                        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})


@router.post("/report/send")
def send_report(month: str | None = None, conn: Connection = Depends(get_db)):
    m = _report_month(month)
    if not report.email_configured():
        raise HTTPException(400, "E-mail is not set up: add SMTP_HOST, SMTP_USER, SMTP_PASSWORD and REPORT_EMAIL to .env")
    try:
        report.send_report(report.build_report(conn, m), m)
    except Exception as e:
        raise HTTPException(502, f"Could not send the e-mail: {e}")
    return {"ok": True, "to": get_settings().report_email}


@router.get("/report/status")
def report_status():
    s = get_settings()
    files = sorted(s.reports_dir.glob("report-*.html"), reverse=True) if s.reports_dir.exists() else []
    return {"email_configured": report.email_configured(), "to": s.report_email,
            "saved": [f.name for f in files[:24]]}


# ------------------------------------------------------------------ CSV exports (off-site backup)
@router.get("/exports")
def list_exports():
    s = get_settings()
    d = s.exports_dir
    folders = sorted((p.name for p in d.iterdir() if p.is_dir() and p.name[:4].isdigit()), reverse=True) if d.exists() else []
    latest = d / "latest"
    files = [{"name": f.name, "size": f.stat().st_size} for f in sorted(latest.glob("*.csv"))] if latest.exists() else []
    return {"folder": str(d), "latest": files, "dated": folders[:30], "keep": s.export_keep}


@router.post("/exports/run")
def run_exports():
    return {"written": tasks.export_csv_files()}
