"""Conservative Whale Alert native-asset transfer observations.

Do not attribute exchange deposits to sales. Mixed address legs are ambiguous.
"""
from decimal import Decimal, InvalidOperation, localcontext
import re

ASSET_BY_CHAIN = {"bitcoin":"BTC", "ethereum":"ETH"}
MIN_USD = Decimal("1000000")
MAX_LAG_MS = 3600000

def _positive(value):
    if type(value) not in (str,int,float,Decimal):
        raise ValueError("Invalid amount")
    try:
        n = Decimal(str(value))
        if not n.is_finite() or not 0 < n < Decimal("1e20"):
            raise ValueError("Amount out of bounds")
        return n
    except InvalidOperation as exc:
        raise ValueError("Invalid amount") from exc

def _owner(legs):
    if not isinstance(legs,list) or not 1 <= len(legs) <= 100:
        return "ambiguous", None
    if not all(isinstance(x,dict) and all(x.get(k) is None or isinstance(x.get(k),str)
               for k in ("owner_type","owner")) for x in legs):
        return "ambiguous", None
    # Never assume that an unlabelled address is outside an exchange.
    owners = {(str(x.get("owner_type") or "").strip().lower(),
               str(x.get("owner") or "").strip().lower()) for x in legs}
    if len(owners)!=1:
        return "ambiguous",None
    kind,name=next(iter(owners))
    if kind=="exchange" and name and name!="unknown":
        return "exchange",name
    if kind and kind not in ("exchange","unknown"):
        return "other_label",name or None
    return "unclassified",None

def parse_alert(message, channel_id, received_ms):
    if not isinstance(message,dict) or message.get("type")!="alert" or message.get("channel_id")!=channel_id:
        raise ValueError("Unexpected alert identity")
    chain=message.get("blockchain")
    asset=ASSET_BY_CHAIN.get(chain) if isinstance(chain,str) else None
    if asset is None or message.get("transaction_type")!="transfer":
        return None
    timestamp=message.get("timestamp")
    tx=message.get("transaction")
    if type(timestamp) is not int or not isinstance(tx,dict) or type(received_ms) is not int:
        raise ValueError("Invalid transaction identity")
    event_ms=timestamp*1000
    if not 0<=received_ms-event_ms<=MAX_LAG_MS:
        return None
    tx_hash=tx.get("hash")
    if not isinstance(tx_hash,str) or not re.fullmatch(r"(?:0x)?[0-9a-fA-F]{64}",tx_hash):
        raise ValueError("Invalid transaction hash")
    if type(tx.get("timestamp")) is not int or tx["timestamp"]!=timestamp:
        raise ValueError("Transaction timestamp mismatch")
    amounts=message.get("amounts")
    subs=tx.get("sub_transactions")
    if not isinstance(amounts,list) or not isinstance(subs,list) or len(amounts)!=1:
        return None
    amount=amounts[0]
    if not isinstance(amount,dict) or amount.get("symbol")!=asset:
        return None
    native=[s for s in subs if isinstance(s,dict) and s.get("symbol")==asset]
    if len(native)!=1 or native[0].get("transaction_type")!="transfer":
        return None
    quantity=_positive(amount.get("amount"))
    usd=_positive(amount.get("value_usd"))
    if usd<MIN_USD:
        return None
    # Only accept one homogeneous owner class on each side. BTC change
    # outputs and mixed exchange/non-exchange ownership stay ambiguous.
    sub=native[0]
    fk,fo=_owner(sub.get("inputs"))
    tk,to=_owner(sub.get("outputs"))
    if fk==tk=="exchange":
        direction="same_exchange" if fo==to else "exchange_to_exchange"
    elif "ambiguous" in (fk,tk):
        direction="ambiguous"
    elif tk=="exchange":
        direction="to_labelled_exchange"
    elif fk=="exchange":
        direction="from_labelled_exchange"
    else:
        direction="unclassified"
    with localcontext() as ctx:
        ctx.prec=50
        quantity=quantity.quantize(Decimal("0.000000000000000001"))
        usd=usd.quantize(Decimal("0.01"))
    if quantity<=0 or quantity>=Decimal("1e20") or usd>=Decimal("1e20"):
        raise ValueError("Rounded amount outside storage bounds")
    return (chain,tx_hash.lower().removeprefix("0x"),asset,event_ms,received_ms,direction,
            fk,tk,quantity,usd)
