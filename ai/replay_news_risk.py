"""Read-only CLI for retrospective reaction diagnostics.

Run: python -m ai.replay_news_risk --as-of 2026-12-03T12:00:00Z --days 7 --limit 100
"""
import argparse
import json
import re
from datetime import datetime, timezone, timedelta
from db.db import get_pool, _owned_cursor
from db.news_reactions import reaction_candles
from ai.news_risk_replay import summarize_replay

def load_watches(cutoff, days, limit, symbol=None):
    end = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
    conditions = ["e.status='watch_only'", "e.evaluated_at >= %s", "e.evaluated_at <= %s"]
    params = [end-timedelta(days=days), end]
    if symbol:
        conditions.append("e.symbol = %s")
        params.append(symbol)
    sql = """
        SELECT e.id,e.symbol,e.market,e.timeframe,e.evaluated_at,e.evidence,e.model_output,
               r.status AS stored_status
        FROM news_risk_evaluations e
        LEFT JOIN news_risk_reactions r ON r.evaluation_id=e.id AND r.observed_at <= %s
        WHERE """ + " AND ".join(conditions) + """
        ORDER BY e.evaluated_at ASC,e.id ASC LIMIT %s
    """
    with _owned_cursor(get_pool().get_connection(), dictionary=True) as cur:
        cur.execute(sql, (end,*params,limit+1))
        return cur.fetchall()

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, help="Explicit offset-aware historical cutoff")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--symbol")
    args = parser.parse_args(argv)
    try:
        cutoff = datetime.fromisoformat(args.as_of.replace("Z","+00:00"))
        if cutoff.tzinfo is None or cutoff > datetime.now(timezone.utc):
            raise ValueError
        if not 1 <= args.days <= 90 or not 1 <= args.limit <= 500:
            raise ValueError
        if args.symbol and not re.fullmatch(r"[A-Za-z0-9]{1,20}", args.symbol):
            raise ValueError
    except ValueError:
        parser.error("Require a nonfuture offset-aware cutoff, days 1–90, limit 1–500, and valid symbol")
    cutoff_ms = int(cutoff.timestamp()*1000)
    cutoff = datetime.fromtimestamp(cutoff_ms / 1000, timezone.utc)
    rows = load_watches(cutoff, args.days, args.limit, args.symbol.upper() if args.symbol else None)
    report = summarize_replay(rows, cutoff_ms, reaction_candles, args.limit)
    print(json.dumps(report, allow_nan=False, indent=2))

if __name__ == "__main__":
    main()
