"""Observed fill accounting, not a complete account ledger.

Do not infer fee-adjusted PnL from ambiguous closedPnl semantics.
Provider-reported closedPnl and fee are presented separately; funding,
transfers, starting equity and complete trade lifecycle are not established.
"""
from decimal import Decimal, localcontext
from wallet_tracker.hyperliquid_lifecycle import reconstruct_episodes
from wallet_tracker.hyperliquid_public import decimal_value, wallet_address, COIN

MAX_ROWS=10000

def summarize_fills(wallet, rows, start_ms, end_ms, coin=None):
    wallet=wallet_address(wallet)
    if (type(start_ms) is not int or type(end_ms) is not int or not 0<=start_ms<end_ms
            or end_ms-start_ms>90*86400000 or (coin is not None and not COIN.fullmatch(coin))):
        raise ValueError("Invalid performance scope")
    result={"wallet":wallet,"start_ms":start_ms,"end_ms":end_ms,"coin":coin,
            "scope":"observed_main_perp_fills_only","history_complete":False,
            "fee_adjusted_net_pnl_usdc":None,"funding_pnl_usdc":None,"roi_pct":None,
            "trade_win_rate_pct":None,"trade_profit_factor":None,"closed_trades":None,
            "drawdown_pct":None,"execution_authorized":False,"ranking_eligible":False}
    if len(rows)>MAX_ROWS:
        return {**result,"status":"sample_limit_exceeded","observed_fills":None,"pairs":[]}
    if not rows:
        return {**result,"status":"no_observed_fills","observed_fills":0,"pairs":[]}
    groups={}
    seen=set()
    with localcontext() as ctx:
        ctx.prec=90
        for t in rows:
            ident=t["tid"]
            asset=t["coin"]
            stamp=t["event_ms"]
            if (not isinstance(ident,str) or not ident.isdigit() or ident in seen
                or not isinstance(asset,str) or not COIN.fullmatch(asset)
                or (coin is not None and asset!=coin) or type(stamp) is not int or not start_ms<=stamp<=end_ms
                or t["action"] not in ("open","increase","reduce","close","flip")):
                raise ValueError("Invalid observed fill")
            seen.add(ident)
            g=groups.setdefault(asset,{"observed_fills":0,"closing_or_reducing_fills":0,
                "reported_closed_pnl_usdc":Decimal(0),"reported_fees_usdc":Decimal(0),
                "observed_notional_usdc":Decimal(0)})
            g["observed_fills"]+=1
            g["closing_or_reducing_fills"]+=int(t["action"] in ("reduce","close","flip"))
            g["reported_closed_pnl_usdc"]+=Decimal(decimal_value(t["closed_pnl_usdc"]))
            g["reported_fees_usdc"]+=Decimal(decimal_value(t["fee_usdc"]))
            g["observed_notional_usdc"]+=Decimal(decimal_value(t["price"],True))*Decimal(decimal_value(t["size"],True))
        totals={k:sum((g[k] for g in groups.values()),Decimal(0)) for k in
                ("reported_closed_pnl_usdc","reported_fees_usdc","observed_notional_usdc")}
        return {**result,"status":"observed_partial_history","observed_fills":len(rows),
                **{k:format(v,"f") for k,v in totals.items()},
                "lifecycle":reconstruct_episodes(rows),
                "pairs":[{"coin":asset,**{k:format(v,"f") if isinstance(v,Decimal) else v
                         for k,v in group.items()}} for asset,group in sorted(groups.items())]}
