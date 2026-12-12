"""Monthly report: one self-contained HTML page (prints nicely to PDF) and optional e-mail."""
from __future__ import annotations

import html
import logging
import smtplib
import ssl
from email.message import EmailMessage

from . import fx, fxmeta, gas
from .config import get_settings
from .stats import add_months, display_pair, month_bounds, month_summary, overview

log = logging.getLogger(__name__)
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def _label(m: str) -> str:
    y, mo = m.split("-")
    return f"{MONTHS[int(mo) - 1]} {y}"


def _n(x, d=2) -> str:
    if x is None:
        return "–"
    s = f"{x:,.{d}f}".replace(",", "'")
    return s


def _bars(items: list[tuple[str, float, str]], unit: str) -> str:
    """Horizontal bar chart as inline SVG (works in e-mail clients and when printing)."""
    if not items:
        return "<p class='muted'>Nothing this month.</p>"
    mx = max(v for _, v, _ in items) or 1
    h = 22 * len(items) + 4
    rows = []
    for i, (name, v, color) in enumerate(items):
        y = 4 + i * 22
        w = 260 * v / mx
        rows.append(f"<text x='0' y='{y + 13}' font-size='12'>{html.escape(name[:24])}</text>"
                    f"<rect x='150' y='{y + 2}' width='{w:.1f}' height='14' rx='3' fill='{color}'/>"
                    f"<text x='{150 + w + 6:.1f}' y='{y + 13}' font-size='12'>{_n(v, 0)}</text>")
    return f"<svg width='480' height='{h}' xmlns='http://www.w3.org/2000/svg' font-family='Helvetica,Arial'>{''.join(rows)}</svg>"


def build_report(conn, month: str, ccy: str | None = None) -> str:
    ccy, _ = display_pair(conn, ccy)
    s = month_summary(conn, month, "spread", ccy)
    paid = month_summary(conn, month, "paid", ccy)
    ov = overview(conn, "paid", month, month, ccy=ccy)
    unavailable = fxmeta.Unavailable()
    unavailable.merge(s)
    unavailable.merge(paid)
    unavailable.merge(ov)
    prev = add_months(month, -1)
    ms, me = month_bounds(month)
    raw_biggest = conn.execute(
        """SELECT e.id, e.name, e.date, e.amount, e.currency, e.amount_chf, e.amount_eur, c.name AS category
           FROM expenses e JOIN categories c ON c.id = e.category_id
           WHERE e.date BETWEEN ? AND ? AND c.is_rent = 0 AND e.deleted_at IS NULL""",
        (ms.isoformat(), me.isoformat())).fetchall()
    book = fx.rate_book(conn)
    if raw_biggest and ccy not in ("CHF", "EUR"):
        book.prefetch(ms, me, {ccy})
    biggest = []
    for r in raw_biggest:
        value, missing = fxmeta.display_value(
            book, r["amount"], r["currency"], r["date"], ccy,
            r["amount_chf"], r["amount_eur"])
        if value is None:
            unavailable.add_row(r)
            continue
        biggest.append({"name": r["name"], "date": r["date"], "category": r["category"], "v": value})
    biggest.sort(key=lambda r: -r["v"])
    biggest = biggest[:8]
    fuel = None
    try:
        gconn = gas.connect()
        try:
            gas.migrate(gconn)
            g = gas.compute(gconn, ccy, conn)
            unavailable.merge(g)
            row = next((x for x in g["monthly"] if x["month"] == month), None)
            if row:
                fuel = row
        finally:
            gconn.close()
    except Exception as e:  # the fuel log is optional
        log.warning("Fuel data not available for the report: %s", e)

    delta = s["delta_pct"]
    kpis = [
        ("Spent (cost of the month)", f"{_n(s['total'])} {ccy}", f"{'+' if (delta or 0) > 0 else ''}{_n(delta, 0)}% vs {_label(prev)}" if delta is not None else ""),
        ("Paid this month", f"{_n(paid['total'])} {ccy}", f"{paid['tx_count']} payments"),
        ("Essential", f"{_n(s['essential'], 0)}", f"non-essential {_n(s['non_essential'], 0)}"),
        ("6-month average", f"{_n(s['six_month_avg'], 0)}", f"same month last year {_n(s['last_year_total'], 0)}"),
    ]
    if s["income"]:
        kpis.append(("Saved", f"{_n(s['savings'], 0)}", f"{_n(s['savings_rate'], 0)}% of income"))
    kpi_html = "".join(f"<div class='kpi'><div class='l'>{html.escape(a)}</div><div class='v'>{b}</div>"
                       f"<div class='s'>{html.escape(c)}</div></div>" for a, b, c in kpis)

    cats = _bars([(c["name"], c["value"], c["color"]) for c in s["by_category"][:10]], ccy)
    changes = sorted(s["by_category"], key=lambda c: -abs(c["value"] - c["prev"]))[:6]
    change_rows = "".join(
        f"<tr><td>{html.escape(c['name'])}</td><td class='r'>{_n(c['value'], 0)}</td><td class='r m'>{_n(c['prev'], 0)}</td>"
        f"<td class='r'>{'+' if c['value'] - c['prev'] > 0 else ''}{_n(c['value'] - c['prev'], 0)}</td></tr>" for c in changes)
    big_rows = "".join(f"<tr><td>{r['date'][8:]}.{r['date'][5:7]}</td><td>{html.escape(r['name'])}</td>"
                       f"<td class='m'>{html.escape(r['category'])}</td><td class='r'>{_n(r['v'])}</td></tr>" for r in biggest)
    budget_rows = "".join(
        f"<tr><td>{html.escape(b['name'])}</td><td class='r'>{_n(b['spent'], 0)} / {_n(b['budget'], 0)}</td>"
        f"<td class='{ 'bad' if b['status'] == 'over' else ''}'>"
        f"{'over' if b['status'] == 'over' else 'rate unavailable' if b['status'] == 'unavailable' else 'ok' if b['status'] == 'ok' else 'close'}</td></tr>"
        for b in s["budgets"])
    trips = "".join(f"<li>{html.escape(t['name'])}: {_n(t['value'], 0)} {ccy}</li>" for t in s["trips"])
    has_cb = paid["cashback"] > 0
    cards = "".join(f"<tr><td>{html.escape(c['name'])}</td><td class='r'>{_n(c['value'])}</td>"
                    + (f"<td class='r m'>{_n(c['cashback']) if c['cashback'] else ''}</td>" if has_cb else "") + "</tr>"
                    for c in paid["by_card"])
    if has_cb:
        cards = (f"<tr><th></th><th class='r'>Paid</th><th class='r'>Cashback</th></tr>{cards}"
                 f"<tr><td><b>Cashback earned</b></td><td></td><td class='r'><b>{_n(paid['cashback'])}</b></td></tr>")
    fuel_html = (f"<p>{_n(fuel['liters'], 1)} l bought for {_n(fuel['spent'])} {ccy}, {_n(fuel['km'], 0)} km driven.</p>"
                 if fuel else "")
    fixed_total = sum(ov["fixed"]) if ov.get("fixed") else 0
    fx_summary = unavailable.summary()
    if fx_summary["count"]:
        affected = "".join(
            f"<li>{html.escape(str(r.get('date') or ''))} · {html.escape(str(r.get('name') or ''))}: "
            f"{_n(r.get('amount'))} {html.escape(str(r.get('currency') or ''))} → –</li>"
            for r in fx_summary["rows"])
        fx_note = (f"<div class='warn'><b>{fx_summary['count']} amount(s) excluded — exchange rate unavailable</b>"
                   f"<ul>{affected}</ul></div>")
    else:
        fx_note = ""

    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Expenses · {_label(month)}</title>
<style>
body{{font:14px/1.45 -apple-system,Helvetica,Arial,sans-serif;color:#1c2030;max-width:820px;margin:24px auto;padding:0 18px}}
h1{{font-size:24px;margin:0 0 2px}} h2{{font-size:16px;margin:22px 0 8px;border-bottom:1px solid #e2e5ec;padding-bottom:4px}}
.muted,.m{{color:#6b7285}} .kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0}}
.kpi{{border:1px solid #e2e5ec;border-radius:10px;padding:10px 12px}} .kpi .l{{font-size:12px;color:#6b7285}}
.kpi .v{{font-size:20px;font-weight:700}} .kpi .s{{font-size:12px;color:#6b7285}}
table{{border-collapse:collapse;width:100%}} td,th{{padding:5px 6px;border-bottom:1px solid #eef0f4;text-align:left}}
.r{{text-align:right;font-variant-numeric:tabular-nums}} .bad{{color:#d64550;font-weight:600}}
.warn{{border:1px solid #d64550;background:#fff4f4;color:#a32632;border-radius:8px;padding:10px 14px;margin:14px 0}}
.warn ul{{margin:6px 0 0;padding-left:20px}}
.cols{{display:grid;grid-template-columns:1fr 1fr;gap:20px}} @media(max-width:640px){{.cols{{grid-template-columns:1fr}}}}
@media print{{body{{margin:0}} a{{display:none}}}}
</style></head><body>
<h1>{_label(month)}</h1>
<div class="muted">Expenses report · amounts in {ccy} · "spent" spreads trips and bookings over the days they cover; "paid" is what left your accounts.</div>
{fx_note}
<div class="kpis">{kpi_html}</div>
<h2>Where it went</h2>{cats}
<div class="cols">
<div><h2>What changed vs {_label(prev)}</h2><table>{change_rows}</table></div>
<div><h2>Biggest payments (rent excluded)</h2><table>{big_rows}</table></div>
</div>
<div class="cols">
<div><h2>Paid with</h2><table>{cards}</table></div>
<div>{f"<h2>Budgets</h2><table>{budget_rows}</table>" if budget_rows else ""}
{f"<h2>Trips</h2><ul>{trips}</ul>" if trips else ""}
<h2>Fixed costs</h2><p>{_n(fixed_total, 0)} {ccy} of regular payments (rent, bills, subscriptions).</p>
{f"<h2>Fuel</h2>{fuel_html}" if fuel_html else ""}</div>
</div>
</body></html>"""


def email_configured() -> bool:
    s = get_settings()
    return bool(s.smtp_host and s.report_email and s.smtp_from)


def send_report(html_text: str, month: str) -> None:
    s = get_settings()
    if not email_configured():
        raise RuntimeError("E-mail is not set up: add SMTP_HOST, SMTP_USER, SMTP_PASSWORD and REPORT_EMAIL to .env")
    msg = EmailMessage()
    msg["Subject"] = f"Expenses · {_label(month)}"
    msg["From"] = s.smtp_from
    msg["To"] = s.report_email
    msg.set_content(f"Your expenses report for {_label(month)} is attached as HTML (open it in a browser).")
    msg.add_alternative(html_text, subtype="html")
    msg.add_attachment(html_text.encode(), maintype="text", subtype="html", filename=f"expenses-{month}.html")
    ctx = ssl.create_default_context()
    if s.smtp_ssl:
        with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=20) as srv:
            if s.smtp_user:
                srv.login(s.smtp_user, s.smtp_password or "")
            srv.send_message(msg)
    else:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as srv:
            srv.starttls(context=ctx)
            if s.smtp_user:
                srv.login(s.smtp_user, s.smtp_password or "")
            srv.send_message(msg)


def save_report(conn, month: str, ccy: str | None = None) -> tuple[str, str]:
    s = get_settings()
    s.reports_dir.mkdir(parents=True, exist_ok=True)
    text = build_report(conn, month, ccy)
    path = s.reports_dir / f"report-{month}.html"
    path.write_text(text, encoding="utf-8")
    return str(path), text
