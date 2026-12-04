"""API for the Wallet Tracking page.

GET endpoints are readable by any authenticated user. Mutations (track /
untrack a wallet) require the trader or admin role -- see TRADER_OR_ADMIN_PREFIXES
in web/app.py.
"""
import logging
import time
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request, Depends
from pydantic import BaseModel, Field, model_validator

import config
from wallet_tracker import analyzer, store
from web.route_audit import audit
from web.auth import require_role
from db.hyperliquid_dashboard import dashboard, overview, leaderboard
from db.hyperliquid_monitor_selection import save_selection, SelectionConflict
from wallet_tracker.chains import CHAINS, is_supported_chain, normalize_wallet

router = APIRouter(prefix="/api/wallets", tags=["wallet-tracking"])
logger = logging.getLogger("web.wallet_routes")


class WalletSettingsRequest(BaseModel):
    enabled: bool = True
    networks: list[str] = Field(min_length=1, max_length=8)
    pools_per_network: int = Field(4, ge=1, le=100)
    min_trade_usd: float = Field(10000, ge=0, le=1e12)
    min_net_usd: float = Field(150000, ge=0, le=1e12)
    auto_track_net_usd: float = Field(500000, ge=0, le=1e12)
    poll_interval_seconds: int = Field(300, ge=15, le=3600)
    retention_days: int = Field(8, ge=1, le=90)
    api_delay_seconds: float = Field(4.0, ge=0.5, le=60)
    token_mode: Literal["all", "selected"] = "all"
    token_addresses: list[str] = Field(default_factory=list, max_length=500)
    birdeye_api_key: Optional[str] = Field(default=None, max_length=255)
    clear_birdeye_api_key: Optional[bool] = Field(default=False)

    @model_validator(mode="after")
    def validate_thresholds(self):
        if self.auto_track_net_usd < self.min_net_usd:
            raise ValueError("auto_track_net_usd must be greater than or equal to min_net_usd")
        if self.min_trade_usd <= 0 or self.min_net_usd <= 0 or self.auto_track_net_usd <= 0:
            raise ValueError("trade and net-flow thresholds must be greater than zero")
        return self


class TrackRequest(BaseModel):
    chain: str
    wallet: str
    label: Optional[str] = Field(default=None, max_length=80)


def _check_period(hours: int) -> int:
    if hours not in config.WALLET_TRACKER_PERIODS_HOURS:
        raise HTTPException(status_code=400, detail=f"period_hours must be one of {config.WALLET_TRACKER_PERIODS_HOURS}")
    return hours


def _check_chain(chain: Optional[str]) -> Optional[str]:
    if chain and not is_supported_chain(chain):
        raise HTTPException(status_code=400, detail=f"Unsupported chain. Allowed: {sorted(CHAINS)}")
    return chain or None


@router.get("/meta")
def wallets_meta():
    settings = store.get_settings()
    return {
        "periods_hours": config.WALLET_TRACKER_PERIODS_HOURS,
        "chains": {k: v["label"] for k, v in CHAINS.items()},
        "min_net_usd": settings["min_net_usd"],
        "auto_track_net_usd": settings["auto_track_net_usd"],
    }


def _mask_api_key(key: str) -> str:
    if not key:
        return ""
    return ("•" * 8) + key[-4:] if len(key) >= 8 else "•" * len(key)


@router.get("/settings")
def wallets_get_settings():
    try:
        data = store.get_settings()
        raw_key = data.pop("birdeye_api_key", "")
        data["birdeye_api_key_masked"] = _mask_api_key(raw_key)
        data["has_birdeye_key"] = bool(raw_key)
        return data
    except Exception as e:
        logger.exception("wallets_get_settings failed")
        raise HTTPException(status_code=500, detail="Failed to load wallet tracker settings")


@router.put("/settings")
def wallets_save_settings(req: WalletSettingsRequest, request: Request = None):
    networks = list(dict.fromkeys(n.strip().lower() for n in req.networks))
    invalid = [n for n in networks if not is_supported_chain(n)]
    if invalid:
        raise HTTPException(status_code=400, detail=f"Unsupported network(s): {invalid}. Allowed: {sorted(CHAINS)}")
    selectors = []
    for raw in req.token_addresses:
        parts = raw.strip().split(":", 1)
        if len(parts) != 2:
            raise HTTPException(status_code=400, detail=f"Token selector must be chain:address: {raw}")
        chain, address = parts[0].lower(), parts[1].strip()
        normalized = normalize_wallet(chain, address)
        if normalized is None:
            raise HTTPException(status_code=400, detail=f"Invalid token address for {chain}: {address}")
        selector = f"{chain}:{normalized}"
        if chain not in networks:
            raise HTTPException(status_code=400, detail=f"Token selector chain {chain} is not enabled in networks")
        if selector not in selectors:
            selectors.append(selector)
    if req.token_mode == "selected" and not selectors:
        raise HTTPException(status_code=400, detail="Add at least one chain:token-address selector or choose All tokens")
    settings = req.model_dump()
    settings["networks"] = networks
    settings["token_addresses"] = selectors

    # Preserve existing secret if input is omitted, masked, or unchanged
    current = store.get_settings()
    existing_key = current.get("birdeye_api_key", "")

    if req.clear_birdeye_api_key:
        settings["birdeye_api_key"] = ""
    elif req.birdeye_api_key is None:
        settings["birdeye_api_key"] = existing_key
    else:
        key_input = req.birdeye_api_key.strip()
        if not key_input or key_input.startswith("•") or key_input.startswith("*"):
            settings["birdeye_api_key"] = existing_key
        else:
            settings["birdeye_api_key"] = key_input

    settings.pop("clear_birdeye_api_key", None)

    try:
        store.save_settings(settings)
        result = store.get_settings()
        raw_key = result.pop("birdeye_api_key", "")
        result["birdeye_api_key_masked"] = _mask_api_key(raw_key)
        result["has_birdeye_key"] = bool(raw_key)
        audit(request, "WALLET_SETTINGS_UPDATED", {
            **{k: v for k, v in settings.items() if k != "birdeye_api_key"},  # never log the key
            "birdeye_key_changed": bool(req.clear_birdeye_api_key) or settings["birdeye_api_key"] != existing_key,
        })
        return result
    except Exception as e:
        logger.exception("wallets_save_settings failed")
        raise HTTPException(status_code=500, detail="Failed to save wallet tracker settings")

@router.get("/status")
def wallets_status():
    try:
        status = store.get_status()
        settings = store.get_settings()
        status["enabled"] = settings["enabled"]
        status["networks"] = settings["networks"]
        status["birdeye_fallback_active"] = bool(settings.get("birdeye_api_key") or getattr(config, "BIRDEYE_API_KEY", ""))
        status["pool_discovery_sources"] = ["GeckoTerminal", "DexScreener", "Database"]
        status["trade_sources"] = ["GeckoTerminal"] + (["Birdeye"] if status["birdeye_fallback_active"] else [])
        return status
    except Exception as e:
        logger.exception("wallets_status failed")
        raise HTTPException(status_code=500, detail="Failed to load wallet tracker status")


@router.get("/positions")
def wallets_positions(
    period_hours: int = Query(24),
    side: Optional[str] = Query(None, pattern="^(BUY|SELL)$"),
    chain: Optional[str] = Query(None),
    min_net_usd: float = Query(0, ge=0, le=1e12),
    limit: int = Query(100, ge=1, le=300),
    only_tracked: bool = Query(False),
):
    _check_period(period_hours)
    _check_chain(chain)
    try:
        return {"positions": store.get_positions(period_hours, side, chain, min_net_usd, limit, only_tracked=only_tracked)}
    except Exception as e:
        logger.exception("wallets_positions failed")
        raise HTTPException(status_code=500, detail="Failed to load wallet positions")


@router.get("/token-flow")
def wallets_token_flow(period_hours: int = Query(24), limit: int = Query(20, ge=1, le=100)):
    _check_period(period_hours)
    try:
        positions = store.get_all_positions_for_period(period_hours)
        flows = analyzer.token_flow(positions)[:limit]
        for f in flows:
            f["chain_label"] = CHAINS.get(f["chain"], {}).get("label", f["chain"])
        return {"flows": flows}
    except Exception as e:
        logger.exception("wallets_token_flow failed")
        raise HTTPException(status_code=500, detail="Failed to load token flow")


@router.get("/events")
def wallets_events(
    limit: int = Query(100, ge=1, le=300),
    since_id: int = Query(0, ge=0),
    chain: Optional[str] = Query(None),
    wallet: Optional[str] = Query(None),
    side: Optional[str] = Query(None, pattern="^(buy|sell|BUY|SELL)$"),
):
    _check_chain(chain)
    if wallet and chain:
        wallet = normalize_wallet(chain, wallet) or wallet
    try:
        return {"events": store.get_events(limit=limit, since_id=since_id, chain=chain, wallet=wallet, side=side)}
    except Exception as e:
        logger.exception("wallets_events failed")
        raise HTTPException(status_code=500, detail="Failed to load wallet events")


@router.get("/tracked")
def wallets_tracked():
    try:
        return {"tracked": store.get_tracked("ACTIVE")}
    except Exception as e:
        logger.exception("wallets_tracked failed")
        raise HTTPException(status_code=500, detail="Failed to load monitored wallets")


@router.post("/tracked")
def wallets_track(req: TrackRequest, request: Request = None):
    _check_chain(req.chain or "invalid")
    wallet = normalize_wallet(req.chain, req.wallet)
    if wallet is None:
        raise HTTPException(status_code=400, detail=f"Not a valid {CHAINS.get(req.chain, {}).get('label', req.chain)} wallet address")
    label = (req.label or "").strip() or None
    try:
        store.track_wallet(req.chain, wallet, label)
        audit(request, "WALLET_TRACKED", {"chain": req.chain, "wallet": wallet, "label": label})
        return {"status": "ok", "chain": req.chain, "wallet": wallet}
    except Exception as e:
        logger.exception("wallets_track failed")
        raise HTTPException(status_code=500, detail="Failed to monitor wallet")


@router.post("/tracked/toggle")
def wallets_toggle_track(req: TrackRequest, request: Request = None):
    _check_chain(req.chain or "invalid")
    wallet = normalize_wallet(req.chain, req.wallet)
    if wallet is None:
        raise HTTPException(status_code=400, detail=f"Not a valid {CHAINS.get(req.chain, {}).get('label', req.chain)} wallet address")
    label = (req.label or "").strip() or None
    try:
        tracked = store.toggle_wallet_tracking(req.chain, wallet, label)
        audit(request, "WALLET_TRACKED" if tracked else "WALLET_UNTRACKED", {"chain": req.chain, "wallet": wallet})
        return {"status": "ok", "tracked": tracked, "chain": req.chain, "wallet": wallet}
    except Exception as e:
        logger.exception("wallets_toggle_track failed")
        raise HTTPException(status_code=500, detail="Failed to toggle wallet monitoring")


@router.delete("/tracked")
def wallets_untrack_by_query(chain: str = Query(...), wallet: str = Query(...), request: Request = None):
    _check_chain(chain)
    normalized = normalize_wallet(chain, wallet) or wallet
    try:
        if not store.untrack_wallet_by_address(chain, normalized):
            raise HTTPException(status_code=404, detail="Monitored wallet not found")
        audit(request, "WALLET_UNTRACKED", {"chain": chain, "wallet": normalized})
        return {"status": "ok", "chain": chain, "wallet": normalized}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("wallets_untrack_by_query failed")
        raise HTTPException(status_code=500, detail="Failed to stop monitoring wallet")


class WalletLabelRequest(BaseModel):
    label: Optional[str] = Field(..., max_length=80)


@router.patch("/tracked/{tracked_id}")
def wallets_edit_label(tracked_id: int, req: WalletLabelRequest, request: Request = None):
    label = (req.label or "").strip() or None
    if not store.set_wallet_label(tracked_id, label):
        raise HTTPException(status_code=404, detail="Active tracked wallet not found")
    audit(request, "WALLET_LABEL_UPDATED", {"tracked_id": tracked_id, "label": label})
    return {"status": "ok", "tracked_id": tracked_id, "label": label}


@router.delete("/tracked/{tracked_id}")
def wallets_untrack(tracked_id: int, request: Request = None):
    try:
        if not store.untrack_wallet(tracked_id):
            raise HTTPException(status_code=404, detail="Monitored wallet not found")
        audit(request, "WALLET_UNTRACKED", {"tracked_id": tracked_id})
        return {"status": "ok", "tracked_id": tracked_id}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("wallets_untrack failed")
        raise HTTPException(status_code=500, detail="Failed to stop monitoring wallet")


@router.get("/performance")
def wallets_performance(period_hours: int = Query(24), metric: Literal["pnl_usd", "roi_pct"] = "pnl_usd",
                        limit: int = Query(100, ge=1, le=300)):
    return {"wallets": store.wallet_performance(_check_period(period_hours), metric, limit)}


class WalletTelegramPreference(BaseModel):
    enabled: bool


@router.put("/tracked/{tracked_id}/telegram")
def wallets_set_telegram(tracked_id: int, req: WalletTelegramPreference, request: Request = None):
    if not store.set_wallet_telegram(tracked_id, req.enabled):
        raise HTTPException(status_code=404, detail="Active tracked wallet not found")
    audit(request, "WALLET_TELEGRAM_ALERTS_SET", {"tracked_id": tracked_id, "enabled": req.enabled})
    return {"enabled": req.enabled}


@router.post("/poll")
def trigger_wallet_poll(request: Request = None):
    """Trigger an on-demand wallet tracker cycle/recompute."""
    try:
        from wallet_tracker import worker
        result = worker.recompute()
        audit(request, "WALLET_POLL_TRIGGERED", {})
        return {"status": "success", "message": "Wallet tracker poll completed", "result": result}
    except Exception as e:
        logger.exception("wallets_poll failed")
        raise HTTPException(status_code=500, detail="Failed to run wallet poll cycle")


class HyperliquidSelectionRequest(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    wallets: list[str] = Field(max_length=5)
    revision: int = Field(ge=0, lt=2**53-1)


@router.get("/hyperliquid/selection")
def hyperliquid_selection():
    try:
        return overview()
    except Exception as exc:
        logger.error("Hyperliquid selection unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Hyperliquid archive unavailable")


@router.put("/hyperliquid/selection")
def hyperliquid_save_selection(req: HyperliquidSelectionRequest, request: Request,
                               user: dict = Depends(require_role("admin", "trader"))):
    try:
        result=save_selection(req.wallets,req.revision)
        audit(request,"HYPERLIQUID_WALLET_SELECTION_UPDATED",{"wallets":result["wallets"],"revision":result["revision"]})
        return result
    except PermissionError:
        raise HTTPException(status_code=403, detail="Selection changes require isolated signal_bot_test")
    except SelectionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid wallet selection")
    except Exception as exc:
        logger.error("Hyperliquid selection update failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Hyperliquid selection unavailable")


@router.get("/hyperliquid/dashboard")
def hyperliquid_dashboard(wallet: str = Query(..., pattern=r"^0x[a-fA-F0-9]{40}$"),
                          days: int = Query(7, ge=1, le=30),
                          coin: str | None = Query(None, pattern=r"^[A-Za-z0-9]{1,30}$")):
    try:
        return dashboard(wallet,days,coin,int(time.time()*1000))
    except Exception as exc:
        logger.error("Hyperliquid archive read failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Hyperliquid dashboard unavailable")


@router.get("/hyperliquid/leaderboard")
def hyperliquid_leaderboard(coin: Literal["BTC","ETH","SOL"] = "BTC",
                            days: int = Query(7,ge=1,le=30),
                            min_fills: int = Query(10,ge=1,le=10000)):
    try:
        return leaderboard(coin,days,int(time.time()*1000),min_fills)
    except Exception as exc:
        logger.error("Hyperliquid leaderboard unavailable (%s)",type(exc).__name__)
        raise HTTPException(status_code=503,detail="Hyperliquid leaderboard unavailable")
