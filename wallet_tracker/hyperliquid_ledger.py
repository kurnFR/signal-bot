"""Bounded provider funding and ledger observations; no cash-flow inference."""
from collections import Counter
from decimal import Decimal, localcontext
import re
from wallet_tracker.hyperliquid_public import COIN,HASH,integer,decimal_value,MAX_FILLS,WINDOW_MS

KINDS=("userFunding","userNonFundingLedgerUpdates")

def parse_ledger(payload,kind,start,end):
    if kind not in KINDS or not isinstance(payload,list) or len(payload)>MAX_FILLS:
        raise ValueError("Invalid ledger response")
    if type(start) is not int or type(end) is not int or not 0<start<=end or end-start>WINDOW_MS:
        raise ValueError("Invalid ledger window")
    rows=[]
    excluded=0
    for item in payload:
        if not isinstance(item,dict) or not isinstance(item.get("delta"),dict):
            raise ValueError("Invalid ledger event")
        stamp=integer(item["time"],2**63-1)
        tx=item.get("hash")
        d=item["delta"]
        typ=d.get("type")
        if not start<=stamp<=end or not isinstance(tx,str) or not HASH.fullmatch(tx):
            raise ValueError("Invalid ledger identity")
        if not isinstance(typ,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}",typ):
            raise ValueError("Invalid ledger type")
        if kind=="userFunding":
            if typ!="funding" or not isinstance(d.get("coin"),str):
                raise ValueError("Invalid funding event")
            if not COIN.fullmatch(d["coin"]):
                excluded+=1
                continue
            # Official example contains leading whitespace in USDC.
            amount=d["usdc"]
            if not isinstance(amount,str):
                raise ValueError("Invalid funding amount")
            normalized={"coin":d["coin"],"usdc":decimal_value(amount.strip()),
                        "signed_size":decimal_value(d["szi"]),
                        "funding_rate":decimal_value(d["fundingRate"])}
        else:
            if typ=="funding":
                raise ValueError("Funding in non-funding stream")
            # Preserve raw delta, including unknown types; do not assume
            # deposits, transfers, vaults or bridge fees are trading returns.
            normalized=d
        rows.append({"event_ms":stamp,"hash":tx.lower(),"type":typ,"delta":normalized})
    return {"kind":kind,"start_ms":start,"end_ms":end,"returned":len(payload),
            "excluded":excluded,"response_cap_reached":len(payload)>=MAX_FILLS,
            "history_complete":False,"events":rows}

def summarize_ledger(funding,ledger):
    if funding["kind"]!=KINDS[0] or ledger["kind"]!=KINDS[1] or any(funding[k]!=ledger[k] for k in ("start_ms","end_ms")):
        raise ValueError("Mixed ledger intervals")
    # A transaction hash can be shared by multiple events; do not deduplicate
    # or accumulate overlapping responses without an authoritative event ID.
    counts=Counter(row["type"] for row in ledger["events"])
    totals={}
    duplicate=False
    seen=set()
    with localcontext() as ctx:
        ctx.prec=90
        for row in funding["events"]:
            d=row["delta"]
            key=(row["event_ms"],row["hash"],d["coin"])
            if key in seen:
                duplicate=True
            seen.add(key)
            totals[d["coin"]]=totals.get(d["coin"],Decimal(0))+Decimal(d["usdc"])
    return {"status":"ambiguous_funding_identity" if duplicate else "observed_ledger_only",
            "start_ms":funding["start_ms"],"end_ms":funding["end_ms"],
            "reported_funding_usdc_by_coin":None if duplicate or not totals else {k:format(v,"f") for k,v in sorted(totals.items())},
            "funding_events":len(funding["events"]),"nonfunding_event_types":dict(counts),
            "funding_capped":funding["response_cap_reached"],"ledger_capped":ledger["response_cap_reached"],
            "history_complete":False,"net_cash_flow_usdc":None,"roi_pct":None,
            "execution_authorized":False,"ranking_eligible":False}
