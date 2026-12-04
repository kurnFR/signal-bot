"""Bounded incremental monitoring for explicitly selected public wallets.

The local rate budget is shared across this worker's wallets, not across
unrelated clients on the same IP. No completeness or profitability claims.
"""
from collections import deque
import time
from wallet_tracker.hyperliquid_public import WINDOW_MS, HyperliquidRateLimited, wallet_address

OVERLAP_MS=300000
MAX_WALLETS=5
POLL_SECONDS=300

class WeightedLimiter:
    def __init__(self, clock=time.monotonic, sleep=time.sleep, budget=600):
        if type(budget) is not int or not 120<=budget<=600:
            raise ValueError("Invalid local weight budget")
        self.clock,self.sleep,self.budget=clock,sleep,budget
        self.events=deque()
        self.cooldown_until=0.0

    def defer(self, seconds):
        self.cooldown_until=max(self.cooldown_until,self.clock()+max(60,seconds))

    def reserve(self, weight):
        if type(weight) is not int or not 0<weight<=self.budget:
            raise ValueError("Invalid request weight")
        while True:
            now=self.clock()
            while self.events and self.events[0][0]<=now-60:
                self.events.popleft()
            used=sum(w for _,w in self.events)
            wait=max(0,self.cooldown_until-now)
            if used+weight>self.budget:
                wait=max(wait,self.events[0][0]+60-now)
            if wait<=0:
                self.events.append((now,weight))
                return
            # Small sleeps allow the caller's interruptible wait to stop.
            self.sleep(min(wait,1.0))

def selected_wallets(values):
    if not isinstance(values,(list,tuple)) or not 1<=len(values)<=MAX_WALLETS:
        raise ValueError("Select one to five public wallet addresses")
    normalized=[wallet_address(v) for v in values]
    if len(normalized)!=len(set(normalized)):
        raise ValueError("Duplicate selected wallet")
    return normalized

def next_window(now_ms, previous):
    """Previous successful reads describe requested intervals, not coverage."""
    if type(now_ms) is not int or now_ms<=WINDOW_MS:
        raise ValueError("Invalid observation clock")
    floor=now_ms-WINDOW_MS
    if previous is None:
        return {"start_ms":floor,"end_ms":now_ms,"prior_gap_ms":None,"previous_capped":False}
    end=previous["fills_end_ms"]
    start=previous["fills_start_ms"]
    capped=previous["response_cap_reached"]
    if any(type(x) is not int for x in (end,start)) or not 0<start<=end<=now_ms or capped not in (0,1):
        raise ValueError("Invalid prior read interval")
    # A cap cannot advance an uncapped request watermark. Retry its start
    # while still inside our maximum lookback. Older gaps remain explicit.
    anchor=start if capped else end
    return {"start_ms":max(floor,anchor-OVERLAP_MS),"end_ms":now_ms,
            "prior_gap_ms":max(0,floor-anchor),"previous_capped":bool(capped)}

def poll_wallet(wallet,client,previous,store,now_ms):
    wallet=wallet_address(wallet)
    window=next_window(now_ms,previous)
    batch=client.fills(wallet,window["start_ms"],window["end_ms"])
    positions=client.positions(wallet)
    batch={**batch,"prior_gap_ms":window["prior_gap_ms"],"previous_capped":window["previous_capped"]}
    saved=store(wallet,batch,positions)
    return {**saved,"wallet":wallet,"window":window,"response_cap_reached":batch["response_cap_reached"],
            "history_complete":False,"execution_authorized":False}

def poll_cycle(wallets,client,limiter,load_previous,store,now_ms,should_continue=lambda:True):
    results=[]
    for wallet in selected_wallets(wallets):
        if not should_continue():
            break
        try:
            results.append(poll_wallet(wallet,client,load_previous(wallet),store,now_ms()))
        except HyperliquidRateLimited as exc:
            limiter.defer(exc.retry_after)
            results.append({"wallet":wallet,"status":"rate_limited","retry_after_seconds":exc.retry_after,
                            "history_complete":False,"execution_authorized":False})
            break
        except Exception as exc:
            # Other selected wallets remain eligible; no cursor advances on failure.
            results.append({"wallet":wallet,"status":"unavailable","error_type":type(exc).__name__,
                            "history_complete":False,"execution_authorized":False})
    return results
