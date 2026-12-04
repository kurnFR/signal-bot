"""Provider-reported daily US ETF flows. Null is unknown, not zero."""
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
import json
import logging
import os
import time
import requests

URL = "https://openapi.sosovalue.com/openapi/v1/etfs/summary-history"
FLAG = "NEWS_ETF_FLOWS_ENABLED"
KEY = "SOSO_API_KEY"
ASSETS = ("BTC", "ETH")
LIMIT = 10
MAX_BYTES = 256 * 1024
INTERVAL = 3600
NY = ZoneInfo("America/New_York")
logger = logging.getLogger(__name__)

def parse_flows(payload, asset, received_ms):
    if asset not in ASSETS or type(received_ms) is not int or received_ms <= 0:
        raise ValueError("Invalid flow observation identity")
    if (not isinstance(payload,dict) or type(payload.get("code")) is not int
            or payload["code"] != 0 or not isinstance(payload.get("data"),list)
            or len(payload["data"]) > LIMIT):
        raise ValueError("Invalid ETF provider response")
    today = datetime.fromtimestamp(received_ms/1000,timezone.utc).astimezone(NY).date()
    seen = set()
    rows = []
    for row in payload["data"]:
        if not isinstance(row,dict):
            raise ValueError("Invalid ETF row")
        raw_day = row.get("date")
        if not isinstance(raw_day,str):
            raise ValueError("Invalid trading date")
        day = date.fromisoformat(raw_day)
        if (day.isoformat()!=raw_day or day>today or day.weekday()>=5
                or day<today-timedelta(days=31) or day in seen):
            raise ValueError("Invalid or duplicate trading day")
        seen.add(day)
        raw = row.get("total_net_inflow")
        amount = None
        if raw is not None:
            if type(raw) not in (int,Decimal,float):
                raise ValueError("Invalid net flow amount")
            try:
                amount = Decimal(str(raw))
                if (not amount.is_finite() or abs(amount)>=Decimal("1e22")
                        or amount != amount.quantize(Decimal("0.00000001"))):
                    raise ValueError("Amount outside supported storage precision")
            except InvalidOperation as exc:
                raise ValueError("Invalid net flow amount") from exc
        # Current US trading day may still be incomplete. Record it as unknown
        # until a subsequent calendar day; do not certify settlement.
        rows.append((asset,day,received_ms,None if day==today else amount))
    return rows

def fetch_flows(asset, api_key, session=None):
    if asset not in ASSETS or not isinstance(api_key,str) or not api_key.strip():
        raise ValueError("Missing ETF provider credentials or unsupported asset")
    own = session is None
    session = requests.Session() if own else session
    try:
        if own:
            session.trust_env = False
        start=time.monotonic()
        with session.get(URL, params={"symbol":asset,"country_code":"US","limit":LIMIT},
                         headers={"x-soso-api-key":api_key,"Accept":"application/json"},
                         timeout=(5,10), allow_redirects=False,stream=True) as response:
            if response.status_code != 200:
                # No automatic retry within cycle, no response body/key in logs.
                raise ValueError("ETF provider HTTP "+str(response.status_code))
            data=bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                data.extend(chunk)
                if len(data)>MAX_BYTES or time.monotonic()-start>25:
                    raise ValueError("ETF response exceeds retrieval limit")
        payload=json.loads(data,parse_float=Decimal)
        return parse_flows(payload,asset,int(time.time()*1000))
    finally:
        if own:
            session.close()

def poll_once(api_key):
    from db.news_etf_flows import store_etf_flows
    from db.db import heartbeat
    errors=[]
    for asset in ASSETS:
        try:
            rows=fetch_flows(asset,api_key)
            if not rows:
                raise ValueError("Empty ETF data")
            store_etf_flows(rows)
        except Exception as exc:
            errors.append(asset)
            logger.warning("ETF flow retrieval unavailable for %s (%s)",asset,type(exc).__name__)
    heartbeat("news_etf_flows",status="error" if errors else "ok",
              detail="Unavailable: "+",".join(errors) if errors else "US spot ETF flows polled")

def run():
    from db.db import heartbeat
    from db.service_control import pause_gate
    while True:
        # Short control interval even though HTTP requests are hourly.
        for _ in range(INTERVAL//60):
            if pause_gate("news_ai","news_etf_flows",60):
                break
            if _==0:
                key=os.getenv(KEY,"").strip()
                if os.getenv(FLAG,"").strip()=="1" and key:
                    poll_once(key)
                else:
                    heartbeat("news_etf_flows",detail="ETF collection disabled or credentials missing")
            time.sleep(60)
