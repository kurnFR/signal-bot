"""Read-only news confirmation research CLI; no paper positions or delivery.

Example: python -m ai.backtest_news_confirmation --symbol BTCUSDT --market futures
    --timeframe 15m --as-of 2026-12-04T04:00:00Z --days 7
"""
import argparse
import json
import re
from datetime import datetime, timezone, timedelta

from ai.news_confirmation_backtest import ResearchSettings, TIMEFRAMES, run_research
from config import BACKTEST_FEE_PCT, BACKTEST_SLIPPAGE_PCT
from db.db import get_pool, _owned_cursor, fetch_settled_funding_events

def load_watches(symbol, market, timeframe, cutoff, days, limit):
    end=cutoff.astimezone(timezone.utc).replace(tzinfo=None)
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("""
            SELECT e.id,e.symbol,e.market,e.timeframe,e.evaluated_at,e.evidence,e.model_output,
                   r.status AS stored_status,r.observed_at,r.result AS reaction
            FROM news_risk_evaluations e
            LEFT JOIN news_risk_reactions r ON r.evaluation_id=e.id AND r.observed_at<=%s
            WHERE e.status='watch_only' AND e.symbol=%s AND e.market=%s AND e.timeframe=%s
              AND e.evaluated_at>=%s AND e.evaluated_at<=%s
            ORDER BY e.evaluated_at ASC,e.id ASC LIMIT %s
        """,(end,symbol,market,timeframe,end-timedelta(days=days),end,limit+1))
        return cur.fetchall()

def load_candles(symbol,market,timeframe,start,end,cutoff):
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("""
            SELECT open_time,close_time,open,high,low,close,is_closed FROM ohlcv
            WHERE symbol=%s AND market=%s AND timeframe=%s AND open_time>=%s AND open_time<%s
              AND close_time<=%s AND is_closed=1
            ORDER BY open_time ASC LIMIT 101
        """,(symbol,market,timeframe,start,end,cutoff))
        return cur.fetchall()

def run_backtest(symbol, market, timeframe, cutoff, days, limit, settings):
    """Shared CLI/API read-only service. All scope and settings checked before I/O."""
    if (not isinstance(cutoff,datetime) or cutoff.tzinfo is None
            or cutoff > datetime.now(timezone.utc)
            or type(days) is not int or not 1<=days<=90
            or type(limit) is not int or not 1<=limit<=500
            or not isinstance(symbol,str) or not re.fullmatch(r"[A-Za-z0-9]{1,20}",symbol)
            or market not in ("spot","futures") or timeframe not in TIMEFRAMES):
        raise ValueError("Invalid research scope or cutoff")
    settings.validate()
    delta=cutoff.astimezone(timezone.utc)-datetime(1970,1,1,tzinfo=timezone.utc)
    ms=(delta.days*86400+delta.seconds)*1000+delta.microseconds//1000
    cutoff=datetime.fromtimestamp(ms/1000,timezone.utc)
    symbol=symbol.upper()
    rows=load_watches(symbol,market,timeframe,cutoff,days,limit)
    funding=fetch_settled_funding_events(symbol,ms-days*86400000,ms) if market=="futures" else []
    result=run_research(rows,symbol,market,timeframe,ms,load_candles,settings,limit,funding)
    result.update(days=days,start_at=(cutoff-timedelta(days=days)).isoformat(),end_at=cutoff.isoformat())
    return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--symbol",required=True)
    p.add_argument("--market",choices=("spot","futures"),required=True)
    p.add_argument("--timeframe",choices=TIMEFRAMES,required=True)
    p.add_argument("--as-of",required=True)
    p.add_argument("--days",type=int,default=7)
    p.add_argument("--limit",type=int,default=500)
    p.add_argument("--equity",type=float,default=5000)
    p.add_argument("--risk-pct",type=float,default=1)
    p.add_argument("--stop-atr",type=float,default=2)
    p.add_argument("--target-r",type=float,default=2)
    p.add_argument("--max-hold-bars",type=int,default=12)
    p.add_argument("--fee-rate",type=float,default=BACKTEST_FEE_PCT)
    p.add_argument("--slippage-rate",type=float,default=BACKTEST_SLIPPAGE_PCT)
    a=p.parse_args(argv)
    settings=ResearchSettings(a.equity,a.risk_pct,a.stop_atr,a.target_r,a.max_hold_bars,a.fee_rate,a.slippage_rate)
    try:
        cutoff=datetime.fromisoformat(a.as_of.replace("Z","+00:00"))
        if (cutoff.tzinfo is None or cutoff>datetime.now(timezone.utc)
                or not 1<=a.days<=90 or not 1<=a.limit<=500
                or not re.fullmatch(r"[A-Za-z0-9]{1,20}",a.symbol)):
            raise ValueError("Invalid research scope or cutoff")
        settings.validate()
        ms=int(cutoff.timestamp()*1000)
        cutoff=datetime.fromtimestamp(ms/1000,timezone.utc)
    except (ValueError,OverflowError) as exc:
        p.error(str(exc))
    result=run_backtest(a.symbol,a.market,a.timeframe,cutoff,a.days,a.limit,settings)
    print(json.dumps(result,allow_nan=False,indent=2))

if __name__=="__main__":
    main()
