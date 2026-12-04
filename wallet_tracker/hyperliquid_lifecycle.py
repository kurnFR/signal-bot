"""Reconstruct observed flat-to-flat episodes using exact rational arithmetic.

A coherent position chain is not proof of complete history. Same-millisecond
ordering and flips are deliberately excluded from the initial model.
"""
from collections import defaultdict
from fractions import Fraction
from decimal import Decimal, localcontext
from wallet_tracker.hyperliquid_public import decimal_value

def _amount(value):
    return Fraction(Decimal(decimal_value(value)))

def _fmt(value):
    with localcontext() as ctx:
        ctx.prec=60
        return format((Decimal(value.numerator)/Decimal(value.denominator)).quantize(Decimal("0.00000001")),"f")

def reconstruct_episodes(rows):
    if len(rows)>10000:
        raise ValueError("Episode sample exceeds limit")
    by_coin=defaultdict(list)
    for row in rows:
        by_coin[row["coin"]].append(row)
    result=[]
    skipped={}
    for coin,items in sorted(by_coin.items()):
        items=sorted(items,key=lambda x:(x["event_ms"],int(x["tid"])))
        if len({x["event_ms"] for x in items})!=len(items):
            skipped[coin]="ambiguous_same_millisecond_order"
            continue
        position=None
        episode=None
        episodes=[]
        for row in items:
            before,after,price,size,fee,reported=map(_amount,(row["start_position"],row["end_position"],
                row["price"],row["size"],row["fee_usdc"],row["closed_pnl_usdc"]))
            side=row["side"]
            if side not in ("A","B") or size<=0 or price<=0 or after!=before+size*(1 if side=="B" else -1):
                raise ValueError("Invalid signed position transition")
            if position is not None and before!=position:
                skipped[coin]="position_chain_discontinuity"
                episodes=[]
                break
            position=after
            if before and after and (before>0)!=(after>0):
                episode=None
                continue
            if not before and after:
                episode={"start":row["event_ms"],"side":"LONG" if after>0 else "SHORT","entry":price,
                         "gross":Fraction(0),"fees":Fraction(0),"reported":Fraction(0),"fills":0}
            if episode is None:
                continue
            if before and abs(after)>abs(before):
                episode["entry"]=(abs(before)*episode["entry"]+size*price)/abs(after)
            elif before and abs(after)<abs(before):
                episode["gross"]+=(1 if before>0 else -1)*(price-episode["entry"])*size
            episode["fees"]+=fee
            episode["reported"]+=reported
            episode["fills"]+=1
            if not after:
                gross=episode["gross"]
                modeled=gross-episode["fees"]
                # The API field semantics require real-data verification.
                # A 1e-5 USDC difference is a diagnostic tolerance, not certification.
                tol=Fraction(1,100000)
                episodes.append({"coin":coin,"side":episode["side"],"opened_ms":episode["start"],
                    "closed_ms":row["event_ms"],"fill_count":episode["fills"],
                    "reconstructed_gross_usdc":_fmt(gross),"reported_fee_usdc":_fmt(episode["fees"]),
                    "modeled_after_fee_usdc":_fmt(modeled),"reported_closed_pnl_usdc":_fmt(episode["reported"]),
                    "reported_matches_gross":abs(episode["reported"]-gross)<=tol,
                    "reported_matches_after_fee":abs(episode["reported"]-modeled)<=tol,
                    "funding_included":False,"complete_history_proven":False})
                episode=None
        result.extend(episodes)
    return {"status":"observed_episode_diagnostics","episodes":result,"observed_flat_to_flat_episodes":len(result),
            "skipped_coins":skipped,"history_complete":False,"fee_semantics_verified":False,
            "ranking_eligible":False,"execution_authorized":False}
