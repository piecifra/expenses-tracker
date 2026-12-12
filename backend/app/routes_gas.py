"""Fuel log endpoints (separate database: gas.db)."""
import datetime as dt
import hashlib

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import currencies, fxmeta, gas
from .db import Connection, get_db, today
from .models import SupportedCurrency
from .routes_misc import CODE_VERSION, _ccy
from .tasks import backup_now

router = APIRouter(prefix="/api/gas")


class FillupIn(BaseModel):
    date: dt.date
    odometer: float = Field(gt=0, lt=10_000_000)
    liters: float | None = Field(None, gt=0, lt=1000)
    price_per_liter: float | None = Field(None, gt=0, lt=100)
    total_price: float | None = Field(None, gt=0, lt=100_000)
    currency: SupportedCurrency | None = None  # None = configured primary (or the old value on update)
    full_tank: bool = True
    level_after: float | None = Field(None, gt=0, lt=1)  # partial fill: how full the tank is afterwards (e.g. 0.75)
    notes: str | None = Field(None, max_length=500)


class GasSettingsIn(BaseModel):
    tank_liters: float = Field(gt=5, le=200)


def _values(body: FillupIn, conn_exp, rate: float | None = None,
            previous_currency: str | None = None) -> dict:
    currency = currencies.normalise(body.currency)
    if not currency:
        currency = currencies.normalise(previous_currency) or currencies.get_config(conn_exp)["primary"]
    if currency != previous_currency:
        try:
            currency = currencies.require_enabled(conn_exp, currency)
        except currencies.CurrencyConfigError as e:
            raise HTTPException(422, str(e))
    try:
        return gas.row_values(conn_exp, body.date.isoformat(), body.odometer, body.liters, body.price_per_liter,
                              body.total_price, currency, body.full_tank, body.notes, rate, body.level_after)
    except ValueError as e:
        raise HTTPException(422, str(e))


def _fillup_response(row) -> dict:
    item = dict(row)
    fxmeta.mark_canonical(
        item, chf_field="total_chf", eur_field="total_eur",
    )
    return item


@router.get("")
def list_fillups(request: Request, ccy: str | None = None, conn: Connection = Depends(gas.get_gas_db),
                 conn_exp: Connection = Depends(get_db)):
    tag = '"' + hashlib.sha1(f"{CODE_VERSION}|{gas.last_modified(conn)}|{request.url}|{today()}".encode()).hexdigest()[:20] + '"'
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag})
    return JSONResponse(gas.compute(conn, _ccy(conn_exp, ccy), conn_exp),
                        headers={"ETag": tag, "Cache-Control": "private, no-cache"})


@router.put("/settings")
def save_settings(body: GasSettingsIn, conn: Connection = Depends(gas.get_gas_db)):
    gas.set_tank_size(conn, round(body.tank_liters, 1))
    gas.touch(conn)
    conn.commit()
    return {"tank_liters": gas.tank_size(conn)}


@router.post("", status_code=201)
def create_fillup(body: FillupIn, conn: Connection = Depends(gas.get_gas_db),
                  conn_exp: Connection = Depends(get_db)):
    v = _values(body, conn_exp)
    conn_exp.commit()  # keep a freshly downloaded exchange rate
    new_id = conn.insert("fillups", v)
    gas.touch(conn)
    conn.commit()
    return _fillup_response(conn.execute("SELECT * FROM fillups WHERE id = ?", (new_id,)).fetchone())


@router.put("/{fid}")
def update_fillup(fid: int, body: FillupIn, conn: Connection = Depends(gas.get_gas_db),
                  conn_exp: Connection = Depends(get_db)):
    old = conn.execute("SELECT * FROM fillups WHERE id = ?", (fid,)).fetchone()
    if not old:
        raise HTTPException(404, "Fill-up not found")
    v = _values(body, conn_exp, old["fx_chf_eur"] if old["date"] == body.date.isoformat() else None,
                previous_currency=old["currency"])
    conn_exp.commit()
    conn.execute(f"UPDATE fillups SET {', '.join(f'{k} = ?' for k in v)} WHERE id = ?", list(v.values()) + [fid])
    gas.touch(conn)
    conn.commit()
    return _fillup_response(conn.execute("SELECT * FROM fillups WHERE id = ?", (fid,)).fetchone())


@router.delete("/{fid}", status_code=204)
def delete_fillup(fid: int, conn: Connection = Depends(gas.get_gas_db)):
    if not conn.execute("DELETE FROM fillups WHERE id = ?", (fid,)).rowcount:
        raise HTTPException(404, "Fill-up not found")
    gas.touch(conn)
    conn.commit()


@router.post("/import")
async def import_fillups(file: UploadFile = File(...), mode: str = Form("append"), dry_run: bool = Form(True),
                         conn: Connection = Depends(gas.get_gas_db), conn_exp: Connection = Depends(get_db)):
    if mode not in ("append", "replace"):
        raise HTTPException(422, "mode must be 'append' or 'replace'")
    data = await file.read()
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(413, "File too large")
    return gas.import_csv(conn, conn_exp, data, mode=mode, dry_run=dry_run)


@router.get("/export.csv")
def export(conn: Connection = Depends(gas.get_gas_db)):
    return Response(gas.export_csv(conn), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="fuel-{today().isoformat()}.csv"'})


@router.get("/backup.db")
def download_backup():
    path = backup_now(which="gas")
    return FileResponse(path, media_type="application/vnd.sqlite3", filename=path.name)
