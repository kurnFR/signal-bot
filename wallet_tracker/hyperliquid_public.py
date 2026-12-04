"""Keyless Hyperliquid main perpetual DEX read-only protocol.

No signing, orders, exchange endpoint, or spot/HIP-3 accounting.
All money fields remain provider-reported decimal strings in USDC units.
"""
from decimal import Decimal, localcontext
import re
import json
import time
import requests
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

URL="https://api.hyperliquid.xyz/info"
WS_URL="wss://api.hyperliquid.xyz/ws"
MAX_FILLS=2000
MAX_BYTES=2*1024*1024
WINDOW_MS=86400000
ADDRESS=re.compile(r"0x[a-fA-F0-9]{40}")
COIN=re.compile(r"[A-Za-z0-9]{1,30}")
HASH=re.compile(r"0x[a-fA-F0-9]{64}")

def connect_websocket(**options):
    from websockets.legacy.client import Connect

    class NoRedirect(Connect):
        def handle_redirect(self, uri):
            raise ValueError("WebSocket redirect refused")

    return NoRedirect(WS_URL, open_timeout=10, close_timeout=5,
                      max_size=1024*1024, max_queue=16, **options)

def wallet_address(value):
    if not isinstance(value,str) or not ADDRESS.fullmatch(value):
        raise ValueError("Invalid Hyperliquid address")
    return value.lower()

def decimal_value(value, positive=False):
    if not isinstance(value,str) or len(value)>48 or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]{1,18})?",value):
        raise ValueError("Invalid decimal field")
    d=Decimal(value)
    if abs(d)>=Decimal("1e20") or (positive and d<=0):
        raise ValueError("Decimal out of bounds")
    if not d:
        return "0"
    result=format(d,"f")
    return result.rstrip("0").rstrip(".") if "." in result else result

def integer(value, maximum=2**64-1):
    if type(value) is not int or not 0<=value<=maximum:
        raise ValueError("Invalid integer")
    return value

def parse_fills(payload,start_ms,end_ms):
    if not isinstance(payload,list) or len(payload)>MAX_FILLS:
        raise ValueError("Invalid fill envelope")
    rows={}
    excluded=0
    for fill in payload:
        if not isinstance(fill,dict) or not isinstance(fill.get("coin"),str):
            raise ValueError("Malformed fill")
        coin=fill["coin"]
        # Only native perpetuals, never remap a spot pair or builder DEX.
        if not COIN.fullmatch(coin) or fill.get("dir") in ("Buy","Sell"):
            excluded+=1
            continue
        if fill.get("feeToken")!="USDC" or fill.get("side") not in ("B","A"):
            raise ValueError("Unsupported fill accounting")
        stamp=integer(fill["time"],2**63-1)
        if not start_ms<=stamp<=end_ms:
            raise ValueError("Fill outside requested window")
        tid=integer(fill["tid"])
        if not HASH.fullmatch(fill.get("hash","")):
            raise ValueError("Invalid transaction hash")
        # Use signed start position and signed executed quantity rather than
        # trusting the display label to distinguish reductions and flips.
        px=decimal_value(fill["px"],True)
        size=decimal_value(fill["sz"],True)
        before=decimal_value(fill["startPosition"])
        with localcontext() as ctx:
            ctx.prec=60
            b=Decimal(before)
            after=b+Decimal(size)*(1 if fill["side"]=="B" else -1)
        if abs(after)>=Decimal("1e20"):
            raise ValueError("Position out of bounds")
        action=("open" if not b else "close" if not after else
                "flip" if (b>0)!=(after>0) else "increase" if abs(after)>abs(b) else "reduce")
        row={"tid":str(tid),"coin":coin,"event_ms":stamp,"tx_hash":fill["hash"].lower(),
             "side":fill["side"],"price":px,"size":size,"start_position":before,
             "end_position":decimal_value(format(after,"f")),"action":action,
             "closed_pnl_usdc":decimal_value(fill["closedPnl"]),"fee_usdc":decimal_value(fill["fee"])}
        if tid in rows and rows[tid]!=row:
            raise ValueError("Conflicting fill identity")
        rows[tid]=row
    return {"fills":sorted(rows.values(),key=lambda x:(x["event_ms"],int(x["tid"]))),
            "returned":len(payload),"excluded":excluded,"response_cap_reached":len(payload)>=MAX_FILLS,
            "history_complete":False}

def parse_positions(payload,received_ms):
    if not isinstance(payload,dict) or not isinstance(payload.get("assetPositions"),list) or len(payload["assetPositions"])>200:
        raise ValueError("Invalid account state")
    stamp=integer(payload["time"],2**63-1)
    if not received_ms-120000<=stamp<=received_ms:
        raise ValueError("Stale or future account state")
    positions=[]
    seen=set()
    for wrapper in payload["assetPositions"]:
        p=wrapper["position"]
        coin=p["coin"]
        if not COIN.fullmatch(coin) or coin in seen or wrapper.get("type")!="oneWay":
            raise ValueError("Unsupported or duplicate position")
        seen.add(coin)
        size=decimal_value(p["szi"])
        if Decimal(size)==0:
            continue
        lev=p["leverage"]
        if lev["type"] not in ("cross","isolated") or not 1<=integer(lev["value"])<=1000:
            raise ValueError("Invalid leverage")
        positions.append({"coin":coin,"side":"LONG" if Decimal(size)>0 else "SHORT",
            "signed_size":size,"entry_price":decimal_value(p["entryPx"],True),
            "position_value_usdc":decimal_value(p["positionValue"],True),
            "unrealized_pnl_usdc":decimal_value(p["unrealizedPnl"]),
            "leverage":lev["value"],"margin_type":lev["type"]})
    return {"source_ms":stamp,"received_ms":received_ms,"positions":positions,
            "account_equity":None,"scope":"main_perp_dex_only","execution_authorized":False}

class HyperliquidRateLimited(ValueError):
    def __init__(self, retry_after):
        super().__init__("Hyperliquid HTTP 429")
        self.retry_after=retry_after

def retry_delay(value, now=None):
    """Respect provider cooldown; malformed values use a conservative minimum."""
    if isinstance(value,str) and len(value)<=128:
        try:
            seconds=int(value)
        except ValueError:
            try:
                stamp=parsedate_to_datetime(value)
                if stamp.tzinfo is None:
                    stamp=stamp.replace(tzinfo=timezone.utc)
                seconds=(stamp-(now or datetime.now(timezone.utc))).total_seconds()
            except (ValueError,TypeError,OverflowError):
                seconds=60
        return max(60,seconds)
    return 60

class HyperliquidPublic:
    def __init__(self,session=None,limiter=None):
        self.limiter=limiter
        self.own=session is None
        self.session=requests.Session() if self.own else session
        if self.own:
            self.session.trust_env=False

    def close(self):
        if self.own:
            self.session.close()

    def _read(self,body):
        if self.limiter is not None:
            # Reserve worst-case response weight before the request, even on error.
            self.limiter.reserve(120 if body["type"] in ("userFillsByTime","userFunding","userNonFundingLedgerUpdates") else 2)
        started=time.monotonic()
        with self.session.post(URL,json=body,timeout=(5,10),allow_redirects=False,stream=True) as response:
            if response.status_code==429:
                raise HyperliquidRateLimited(retry_delay(response.headers.get("Retry-After")))
            if response.status_code!=200:
                raise ValueError("Hyperliquid HTTP "+str(response.status_code))
            data=bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                data.extend(chunk)
                if len(data)>MAX_BYTES or time.monotonic()-started>25:
                    raise ValueError("Hyperliquid response limit")
        return json.loads(data),int(time.time()*1000)

    def fills(self,wallet,start,end):
        wallet=wallet_address(wallet)
        if type(start) is not int or type(end) is not int or not 0<start<=end or end-start>WINDOW_MS:
            raise ValueError("Invalid bounded fill interval")
        payload,received=self._read({"type":"userFillsByTime","user":wallet,"startTime":start,
                                     "endTime":end,"aggregateByTime":False})
        return {**parse_fills(payload,start,end),"received_ms":received,"start_ms":start,"end_ms":end}

    def positions(self,wallet):
        payload,received=self._read({"type":"clearinghouseState","user":wallet_address(wallet),"dex":""})
        return parse_positions(payload,received)


    def ledger(self,wallet,start,end,kind):
        from wallet_tracker.hyperliquid_ledger import KINDS,parse_ledger
        wallet=wallet_address(wallet)
        if kind not in KINDS or type(start) is not int or type(end) is not int or not 0<start<=end or end-start>WINDOW_MS:
            raise ValueError("Invalid ledger request")
        payload,received=self._read({"type":kind,"user":wallet,"startTime":start,"endTime":end})
        return {**parse_ledger(payload,kind,start,end),"received_ms":received}
