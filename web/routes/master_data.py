import time
import uuid
import threading
import logging
import re
from concurrent.futures import CancelledError
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path as ApiPath, Query, Request
from pydantic import BaseModel, Field, field_validator
from typing import Optional

from db.db import get_pool, upsert_ohlcv, fetch_ohlcv_df
from collectors.backfill_klines import fetch_klines, klines_to_rows, KLINE_FETCH_LIMIT
from config import SPOT_KLINE_URL, FUTURES_KLINE_URL
from features.build_features import build_one
from web import job_store
from web.auth import log_audit, require_admin
from web.route_audit import audit

router = APIRouter(prefix="/api/master-data", tags=["master-data"])
logger = logging.getLogger("web.master_data")

VALID_MARKETS = {"spot", "futures"}
VALID_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{2,20}$")
VALID_TIMEFRAMES = {
    "1m", "3m", "5m", "15m", "30m",
    "1h", "2h", "4h", "6h", "8h", "12h",
    "1d", "3d", "1w", "1M"
}

# Live job state (this process) mirrored to the database by web.job_store.
JOBS = {}
JOBS_LOCK = threading.RLock()


def _persist(job_id: str) -> None:
    job = JOBS.get(job_id)
    if job:
        job_store.save_job(_job_snapshot(job))


def _job_snapshot(job: dict) -> dict:
    return {key: value for key, value in job.items() if key != "cancel_event"}


def _begin_job(job_id: str, message: str):
    with JOBS_LOCK:
        job = JOBS[job_id]
        event = job.setdefault("cancel_event", threading.Event())

        def checkpoint():
            if event.is_set():
                raise CancelledError

        checkpoint()
        job.update(status="running", message=message, updated_at=time.time())
        _persist(job_id)
        return checkpoint


def _finish_job(job_id: str, status: str, message: str, **fields) -> None:
    with JOBS_LOCK:
        job = JOBS[job_id]
        if job.get("cancel_event") and job["cancel_event"].is_set():
            status, message = "cancelled", "Cancelled. Any completed batches were retained."
            fields.pop("progress", None)
        job.update(status=status, message=message, updated_at=time.time(), **fields)
        job.pop("cancel_event", None)
        _persist(job_id)


class BackfillRequest(BaseModel):
    symbol: str = Field(..., min_length=2, max_length=20, json_schema_extra={"example": "BTCUSDT"})
    market: str = Field("spot", json_schema_extra={"example": "spot"})  # spot or futures
    timeframe: str = Field("1h", json_schema_extra={"example": "1h"})   # 1m, 5m, 15m, 1h, 4h, 1d
    years: float = Field(1.0, ge=0.01, le=10.0, json_schema_extra={"example": 1.0})
    auto_compute_features: bool = Field(True, json_schema_extra={"example": True})

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        clean = value.strip().upper()
        if not VALID_SYMBOL_PATTERN.fullmatch(clean):
            raise ValueError("Symbol must contain only 2-20 letters or digits")
        return clean

    @field_validator("market")
    @classmethod
    def validate_market(cls, v: str) -> str:
        clean = v.strip().lower()
        if clean not in VALID_MARKETS:
            raise ValueError(f"Market must be one of: {sorted(VALID_MARKETS)}")
        return clean

    @field_validator("timeframe")
    @classmethod
    def validate_timeframe(cls, v: str) -> str:
        clean = v.strip()
        if clean not in VALID_TIMEFRAMES:
            raise ValueError(f"Timeframe must be one of: {sorted(VALID_TIMEFRAMES)}")
        return clean


class FeatureBuildRequest(BaseModel):
    symbol: str = Field(..., min_length=2, max_length=20, json_schema_extra={"example": "BTCUSDT"})
    market: str = Field("spot", json_schema_extra={"example": "spot"})
    timeframe: str = Field("1h", json_schema_extra={"example": "1h"})

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        clean = value.strip().upper()
        if not VALID_SYMBOL_PATTERN.fullmatch(clean):
            raise ValueError("Symbol must contain only 2-20 letters or digits")
        return clean

    @field_validator("market")
    @classmethod
    def validate_market(cls, v: str) -> str:
        clean = v.strip().lower()
        if clean not in VALID_MARKETS:
            raise ValueError(f"Market must be one of: {sorted(VALID_MARKETS)}")
        return clean

    @field_validator("timeframe")
    @classmethod
    def validate_timeframe(cls, v: str) -> str:
        clean = v.strip()
        if clean not in VALID_TIMEFRAMES:
            raise ValueError(f"Timeframe must be one of: {sorted(VALID_TIMEFRAMES)}")
        return clean


def _run_backfill_job(job_id: str, symbol: str, market: str, timeframe: str, years: float, auto_compute_features: bool):
    try:
        checkpoint = _begin_job(
            job_id, f"Initializing backfill for {symbol} {market} {timeframe} ({years} years)..."
        )

        url = SPOT_KLINE_URL if market == "spot" else FUTURES_KLINE_URL
        end_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        start_ms = int((datetime.now(timezone.utc) - timedelta(days=365 * years)).timestamp() * 1000)
        total_time_span = max(1, end_ms - start_ms)

        cursor = start_ms
        total_rows = 0

        while cursor < end_ms:
            checkpoint()
            raw = fetch_klines(url, symbol, timeframe, cursor, end_ms)
            if not raw:
                break
            rows = klines_to_rows(symbol, market, timeframe, raw)
            checkpoint()
            upsert_ohlcv(rows)
            total_rows += len(rows)

            last_open_time = raw[-1][0]
            next_cursor = last_open_time + 1
            if next_cursor <= cursor:
                break
            cursor = next_cursor

            # Calculate progress
            progress_pct = min(95.0, round(((cursor - start_ms) / total_time_span) * 90.0, 1))
            with JOBS_LOCK:
                JOBS[job_id]["progress"] = progress_pct
                JOBS[job_id]["candles_fetched"] = total_rows
                if JOBS[job_id]["status"] != "cancelling":
                    JOBS[job_id]["message"] = f"Fetched & upserted {total_rows:,} candles..."
                JOBS[job_id]["updated_at"] = time.time()
                _persist(job_id)

            if len(raw) < KLINE_FETCH_LIMIT:
                break

            time.sleep(0.15)  # respectful of rate limits

        checkpoint()
        if auto_compute_features and total_rows > 0:
            with JOBS_LOCK:
                checkpoint()
                JOBS[job_id]["progress"] = 96.0
                JOBS[job_id]["message"] = f"Backfill complete ({total_rows:,} candles). Computing indicators (RSI, MACD, ATR, S/R, Fib)..."
                JOBS[job_id]["updated_at"] = time.time()
                _persist(job_id)

            try:
                feat_count = build_one(symbol, market, timeframe, checkpoint=checkpoint)
                msg = f"Completed successfully: {total_rows:,} candles backfilled, {feat_count:,} features computed."
            except CancelledError:
                raise
            except Exception as exc:
                logger.warning("Feature computation failed (%s)", type(exc).__name__)
                msg = f"Candles backfilled ({total_rows:,}), but feature calculation failed. Check server logs for details."
        else:
            msg = f"Backfill complete: {total_rows:,} candles stored."

        _finish_job(job_id, "completed", msg, progress=100.0, candles_fetched=total_rows)
    except CancelledError:
        _finish_job(job_id, "cancelled", "Cancelled. Any completed batches were retained.")
    except Exception as exc:
        logger.warning("Backfill job %s failed (%s)", job_id, type(exc).__name__)
        _finish_job(job_id, "failed", "Backfill failed. Check server logs for details.")


def _run_features_job(job_id: str, symbol: str, market: str, timeframe: str):
    try:
        checkpoint = _begin_job(job_id, f"Computing indicators for {symbol} {market} {timeframe}...")
        count = build_one(symbol, market, timeframe, checkpoint=checkpoint)
        _finish_job(
            job_id, "completed",
            f"Successfully computed {count:,} feature rows for {symbol} {market} {timeframe}.",
            progress=100.0,
        )
    except CancelledError:
        _finish_job(job_id, "cancelled", "Cancelled. Any completed batches were retained.")
    except Exception as exc:
        logger.warning("Feature job %s failed (%s)", job_id, type(exc).__name__)
        _finish_job(job_id, "failed", "Failed to compute features. Check server logs for details.")


@router.get("/coverage")
def get_data_coverage():
    conn = get_pool().get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Query OHLCV coverage
        cur.execute("""
            SELECT 
                symbol, market, timeframe, 
                COUNT(*) as candle_count,
                MIN(open_time) as min_open_time,
                MAX(close_time) as max_close_time,
                MIN(open_time_wib) as min_wib,
                MAX(close_time_wib) as max_wib
            FROM ohlcv
            GROUP BY symbol, market, timeframe
            ORDER BY symbol, market, FIELD(timeframe, "1m", "5m", "15m", "1h", "4h", "1d")
        """)
        ohlcv_rows = cur.fetchall()

        # Query Features count
        cur.execute("""
            SELECT symbol, market, timeframe, COUNT(*) as feature_count
            FROM features
            GROUP BY symbol, market, timeframe
        """)
        feature_counts = {(r["symbol"], r["market"], r["timeframe"]): r["feature_count"] for r in cur.fetchall()}

        cur.close()

        total_candles = sum(r["candle_count"] for r in ohlcv_rows)
        symbols_set = set(r["symbol"] for r in ohlcv_rows)

        items = []
        for r in ohlcv_rows:
            key = (r["symbol"], r["market"], r["timeframe"])
            f_count = feature_counts.get(key, 0)
            items.append({
                "symbol": r["symbol"],
                "market": r["market"],
                "timeframe": r["timeframe"],
                "candleCount": r["candle_count"],
                "featureCount": f_count,
                "hasFeatures": f_count > 0,
                "minOpenTime": r["min_open_time"],
                "maxCloseTime": r["max_close_time"],
                "startDate": str(r["min_wib"]) if r["min_wib"] else None,
                "endDate": str(r["max_wib"]) if r["max_wib"] else None,
            })

        return {
            "summary": {
                "totalCandles": total_candles,
                "distinctSymbols": len(symbols_set),
                "coverageEntries": len(items),
            },
            "coverage": items,
        }
    finally:
        conn.close()


@router.post("/backfill")
def trigger_backfill(req: BackfillRequest, background_tasks: BackgroundTasks, request: Request = None):
    symbol = req.symbol.strip().upper()
    market = req.market.strip().lower()
    timeframe = req.timeframe.strip()

    job_id = str(uuid.uuid4())[:8]
    now = time.time()
    job_info = {
        "id": job_id,
        "type": "backfill",
        "symbol": symbol,
        "market": market,
        "timeframe": timeframe,
        "years": req.years,
        "status": "queued",
        "progress": 0.0,
        "candles_fetched": 0,
        "message": f"Queued backfill for {symbol} {market} {timeframe}...",
        "created_at": now,
        "updated_at": now,
    }

    with JOBS_LOCK:
        JOBS[job_id] = {**job_info, "cancel_event": threading.Event()}
        _persist(job_id)

    # Launch background thread
    thread = threading.Thread(
        target=_run_backfill_job,
        args=(job_id, symbol, market, timeframe, req.years, req.auto_compute_features),
        daemon=True
    )
    thread.start()
    audit(request, "MASTER_DATA_BACKFILL_STARTED", {
        "job_id": job_id, "symbol": symbol, "market": market, "timeframe": timeframe, "years": req.years})

    return job_info


@router.post("/build-features")
def trigger_build_features(req: FeatureBuildRequest, request: Request = None):
    symbol = req.symbol.strip().upper()
    market = req.market.strip().lower()
    timeframe = req.timeframe.strip()

    job_id = str(uuid.uuid4())[:8]
    now = time.time()
    job_info = {
        "id": job_id,
        "type": "build_features",
        "symbol": symbol,
        "market": market,
        "timeframe": timeframe,
        "status": "queued",
        "progress": 0.0,
        "message": f"Queued feature computation for {symbol} {market} {timeframe}...",
        "created_at": now,
        "updated_at": now,
    }

    with JOBS_LOCK:
        JOBS[job_id] = {**job_info, "cancel_event": threading.Event()}
        _persist(job_id)

    thread = threading.Thread(
        target=_run_features_job,
        args=(job_id, symbol, market, timeframe),
        daemon=True
    )
    thread.start()
    audit(request, "MASTER_DATA_FEATURES_STARTED", {
        "job_id": job_id, "symbol": symbol, "market": market, "timeframe": timeframe})

    return job_info


@router.get("/jobs")
def list_jobs():
    with JOBS_LOCK:
        live = [
            _job_snapshot(job) | {
                "can_cancel": job["status"] in {"queued", "running"} and "cancel_event" in job
            }
            for job in JOBS.values()
        ]
    return {"jobs": job_store.merge_jobs(live, job_store.list_jobs(30), 30)}


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        job = _job_snapshot(job) if job else None
    if not job:
        job = job_store.load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/jobs/{job_id}/cancel", status_code=202)
def cancel_job(request: Request, job_id: str = ApiPath(..., max_length=64, pattern=r"^[A-Za-z0-9_-]+$")):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            if job_store.load_job(job_id) is None:
                raise HTTPException(status_code=404, detail="Job not found")
            raise HTTPException(status_code=409, detail="Job not running in this process")
        event = job.get("cancel_event")
        if job["status"] == "cancelling" and event is not None:
            return _job_snapshot(job)
        if job["status"] not in {"queued", "running"} or event is None:
            raise HTTPException(status_code=409, detail="Job not running in this process")
        event.set()
        job.update(status="cancelling", message="Stopping after the current batch.", updated_at=time.time())
        _persist(job_id)
        result = _job_snapshot(job)
    user = request.state.user
    log_audit("MASTER_DATA_JOB_CANCEL_REQUESTED", str(user["username"]), user["id"],
              {"job_id": job_id}, request.client.host if request.client else "unknown")
    return result


_DELETE_BATCH = 50_000
_ACTIVE_JOB_STATES = set(job_store.ACTIVE_STATES)


def _delete_in_batches(cur, conn, table: str, symbol: str, market: str, timeframe: str) -> int:
    total = 0
    while True:
        cur.execute(
            f"DELETE FROM {table} WHERE symbol=%s AND market=%s AND timeframe=%s LIMIT {_DELETE_BATCH}",
            (symbol, market, timeframe),
        )
        n = cur.rowcount
        conn.commit()
        total += n
        if n < _DELETE_BATCH:
            return total


@router.delete("/dataset")
def delete_dataset(
    request: Request,
    symbol: str = Query(..., min_length=2, max_length=20),
    market: str = Query(...),
    timeframe: str = Query(...),
    scope: str = Query("features", pattern="^(features|all)$"),
    admin: dict = Depends(require_admin),
):
    """Admin: delete computed features (rebuildable) or the whole dataset (candles + features).

    Refused with 409 while an active deployment uses the dataset or a job is running for it.
    """
    symbol = symbol.strip().upper()
    market = market.strip().lower()
    timeframe = timeframe.strip()
    if not VALID_SYMBOL_PATTERN.match(symbol) or market not in VALID_MARKETS or timeframe not in VALID_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="Invalid symbol, market or timeframe")

    with JOBS_LOCK:
        for job in JOBS.values():
            if (job.get("symbol"), job.get("market"), job.get("timeframe")) == (symbol, market, timeframe) \
                    and job.get("status") in _ACTIVE_JOB_STATES:
                raise HTTPException(status_code=409, detail="A backfill or feature job is running for this dataset")

    conn = get_pool().get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM paper_configs WHERE symbol=%s AND market=%s AND timeframe=%s AND archived_at IS NULL",
            (symbol, market, timeframe),
        )
        in_use = int(cur.fetchone()[0])
        if in_use:
            raise HTTPException(
                status_code=409,
                detail=f"{in_use} active paper deployment(s) use this dataset. Archive them first.",
            )
        features_deleted = _delete_in_batches(cur, conn, "features", symbol, market, timeframe)
        candles_deleted = _delete_in_batches(cur, conn, "ohlcv", symbol, market, timeframe) if scope == "all" else 0
        cur.close()
    finally:
        conn.close()

    log_audit(
        "MASTER_DATA_DELETED", admin["username"], admin["id"],
        {"symbol": symbol, "market": market, "timeframe": timeframe, "scope": scope,
         "features_deleted": features_deleted, "candles_deleted": candles_deleted},
        request.client.host if request.client else "unknown",
    )
    return {"status": "success", "scope": scope, "features_deleted": features_deleted, "candles_deleted": candles_deleted}
