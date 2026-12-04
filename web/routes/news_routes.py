"""
API Router for the News AI Overlay strategy's visibility panel.

Mostly read-only: this exposes what the Phase 1-3 pollers have collected/evaluated/
acted on (news_events, news_ai_signals) so it can be shown in the dashboard.
It does not trigger any polling, AI calls, or trades itself -- those remain
collectors/news_poller.py, collectors/econ_calendar_poller.py,
ai/news_strategy_engine.py and ai/news_execution.py, run as separate
long-running processes. See docs/NEWS_AI.md.
"""
import logging
from datetime import datetime, timezone
from threading import BoundedSemaphore
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field

from db.db import get_recent_news_signals, get_recent_news_events, get_news_overlay_stats, get_recent_news_risk_evaluations
from db.news_reactions import reaction_performance
from db.news_market_reconciliation import reconcile_evaluation
from db.news_source_reviews import store_source_review, list_source_reviews
from db.news_ai_control import (
    dismiss_news_signal, get_settings_detail, reset_settings, set_settings,
)
from web.auth import log_audit, require_admin, require_role
from ai.backtest_news_confirmation import run_backtest
from ai.news_confirmation_backtest import ResearchSettings
from db.news_confirmation_research import save_research_report, list_research_reports, get_research_report
from ai.news_promotion_readiness import assess_promotion_readiness
from db.news_confirmation_validation import register_plan, get_plan, finalize_plan, ValidationConflict
from db.db import get_strategy_auto_promotion_policy
from web.route_audit import audit
from config import BACKTEST_FEE_PCT, BACKTEST_SLIPPAGE_PCT

router = APIRouter(prefix="/api/news", tags=["news-ai-overlay"])
logger = logging.getLogger("web.news_routes")


@router.get("/stats")
def news_stats():
    try:
        return get_news_overlay_stats()
    except Exception as e:
        logger.error("news_stats failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to load News AI stats")


@router.get("/signals")
def news_signals(limit: int = 50):
    try:
        return {"signals": get_recent_news_signals(limit=limit)}
    except Exception as e:
        logger.error("news_signals failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to load News AI signals")


@router.get("/events")
def news_events(limit: int = 30):
    try:
        return {"events": get_recent_news_events(limit=limit)}
    except Exception as e:
        logger.error("news_events failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to load news events")


RiskStatus = Literal["watch_only", "market_data_unavailable", "model_output_unavailable",
                     "no_directional_signal", "model_candidate"]


@router.get("/risk-evaluations")
def news_risk_evaluations(
    limit: int = Query(50, ge=1, le=100),
    symbol: str | None = Query(None, min_length=1, max_length=20, pattern=r"^[A-Za-z0-9]+$"),
    status: RiskStatus | None = None,
    before_id: int | None = Query(None, gt=0),
):
    """Read persisted evidence only. No model calls, execution or Telegram."""
    try:
        return get_recent_news_risk_evaluations(limit, symbol, status, before_id)
    except Exception as e:
        logger.error("news_risk_evaluations failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to load News AI risk evaluations")


@router.get("/risk-reconciliation/{evaluation_id}")
def risk_reconciliation(evaluation_id: int = Path(..., gt=0)):
    try:
        return reconcile_evaluation(evaluation_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    except Exception as exc:
        logger.error("market reconciliation failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Market reconciliation unavailable")


@router.get("/risk-performance")
def news_risk_performance(
    days: int = Query(30, ge=1, le=90),
    symbol: str | None = Query(None, min_length=1, max_length=20, pattern=r"^[A-Za-z0-9]+$"),
    timeframe: str | None = Query(None, pattern=r"^[1-9][0-9]{0,2}[mhdw]$"),
):
    """Watch prediction diagnostics, not paper or realized trading results."""
    try:
        return reaction_performance(days, symbol, timeframe)
    except Exception as e:
        logger.error("news_risk_performance failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to load News AI risk performance")


class ConfirmationBacktestRequest(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    save_result: bool = False
    symbol: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9]+$")
    market: Literal["spot", "futures"]
    timeframe: Literal["1m", "5m", "15m", "1h", "4h", "1d"]
    as_of: str = Field(min_length=20, max_length=40)
    days: int = Field(default=7, ge=1, le=30)
    limit: int = Field(default=100, ge=1, le=100)
    initial_equity: float = Field(default=5000.0, ge=1, le=1e9, allow_inf_nan=False)
    risk_pct: float = Field(default=1.0, ge=0.01, le=5, allow_inf_nan=False)
    stop_atr: float = Field(default=2.0, ge=0.25, le=10, allow_inf_nan=False)
    target_r: float = Field(default=2.0, ge=0.25, le=10, allow_inf_nan=False)
    max_hold_bars: int = Field(default=12, ge=1, le=100)
    fee_rate: float | None = Field(default=None, ge=0, le=0.1, allow_inf_nan=False)
    slippage_rate: float | None = Field(default=None, ge=0, le=0.1, allow_inf_nan=False)


# Limit simultaneous expensive research requests per web process; the existing
# API compute rate limiter also applies. No job or trade is persisted.
_research_slot = BoundedSemaphore(1)


@router.post("/confirmation-backtest")
def confirmation_backtest(req: ConfirmationBacktestRequest, request: Request,
                          user: dict = Depends(require_role("admin", "trader"))):
    try:
        cutoff = datetime.fromisoformat(req.as_of.replace("Z", "+00:00"))
        if cutoff.tzinfo is None or cutoff > datetime.now(timezone.utc):
            raise ValueError("Require an offset-aware, nonfuture cutoff")
        settings = ResearchSettings(req.initial_equity, req.risk_pct, req.stop_atr,
            req.target_r, req.max_hold_bars,
            BACKTEST_FEE_PCT if req.fee_rate is None else req.fee_rate,
            BACKTEST_SLIPPAGE_PCT if req.slippage_rate is None else req.slippage_rate)
        settings.validate()
    except (ValueError, OverflowError):
        raise HTTPException(status_code=422, detail="Invalid research settings or cutoff")
    if not _research_slot.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="A confirmation backtest is already running",
                            headers={"Retry-After": "10"})
    try:
        result = run_backtest(req.symbol, req.market, req.timeframe, cutoff, req.days, req.limit, settings)
        if req.save_result:
            saved = save_research_report(result, user["id"])
            audit(request, "NEWS_CONFIRMATION_RESEARCH_SAVED", {"run_id": saved["id"], "report_sha256": saved["report_sha256"], "symbol": result["symbol"], "promotion_eligible": False})
            return {**result, "saved_run": saved}
        return result
    except Exception as exc:
        logger.error("confirmation_backtest failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Confirmation backtest unavailable; check research data and database health")
    finally:
        _research_slot.release()


@router.get("/confirmation-history")
def confirmation_history(symbol: str | None = Query(None, min_length=1, max_length=20, pattern=r"^[A-Za-z0-9]+$"),
                         before_id: int | None = Query(None, gt=0),
                         limit: int = Query(20, ge=1, le=50)):
    try:
        return list_research_reports(symbol, before_id, limit)
    except Exception as exc:
        logger.error("confirmation history failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Research history unavailable")


@router.get("/confirmation-history/{run_id}")
def confirmation_history_detail(run_id: int = Path(..., gt=0)):
    try:
        return get_research_report(run_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Research run not found")
    except Exception as exc:
        logger.error("confirmation report failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Research report unavailable or integrity check failed")


@router.get("/confirmation-promotion-review")
def confirmation_promotion_review(development_run_id: int = Query(..., gt=0),
                                  validation_run_id: int = Query(..., gt=0)):
    if development_run_id == validation_run_id:
        raise HTTPException(status_code=422, detail="Select two distinct archived research runs")
    try:
        development = get_research_report(development_run_id)
        validation = get_research_report(validation_run_id)
        return assess_promotion_readiness(development, validation, get_strategy_auto_promotion_policy())
    except LookupError:
        raise HTTPException(status_code=404, detail="Research run not found")
    except Exception as exc:
        logger.error("confirmation promotion review failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Research readiness review unavailable")


class ValidationRegistrationRequest(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    development_run_id: int = Field(gt=0)
    days: int = Field(default=30, ge=7, le=30)


@router.post("/confirmation-validation")
def register_confirmation_validation(req: ValidationRegistrationRequest, request: Request,
                                     user: dict = Depends(require_role("admin", "trader"))):
    try:
        result = register_plan(req.development_run_id, req.days, user["id"])
        audit(request, "NEWS_CONFIRMATION_VALIDATION_REGISTERED", {"plan_id": result["id"], "protocol_sha256": result["protocol_sha256"]})
        return result
    except LookupError:
        raise HTTPException(status_code=404, detail="Development research run not found")
    except ValidationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError:
        raise HTTPException(status_code=422, detail="Development run or validation policy is not eligible for registration")
    except Exception as exc:
        logger.error("confirmation validation registration failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Validation registration unavailable")


@router.get("/confirmation-validation/{plan_id}")
def confirmation_validation(plan_id: int = Path(..., gt=0)):
    try:
        return get_plan(plan_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Validation plan not found")
    except Exception as exc:
        logger.error("confirmation validation lookup failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Validation plan unavailable or integrity check failed")


@router.post("/confirmation-validation/{plan_id}/finalize")
def finalize_confirmation_validation(request: Request, plan_id: int = Path(..., gt=0),
                                     user: dict = Depends(require_role("admin", "trader"))):
    if not _research_slot.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="A confirmation research computation is already running")
    try:
        result = finalize_plan(plan_id, user["id"])
        audit(request, "NEWS_CONFIRMATION_VALIDATION_FINALIZED", {"plan_id": plan_id, "result_sha256": result["result_sha256"]})
        return result
    except LookupError:
        raise HTTPException(status_code=404, detail="Validation plan not found")
    except ValueError:
        raise HTTPException(status_code=409, detail="Validation not ready, protocol changed or integrity check failed")
    except Exception as exc:
        logger.error("confirmation validation finalization failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Validation finalization unavailable")
    finally:
        _research_slot.release()


class SourceReviewRequest(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    event_id: int = Field(gt=0)
    outcome: Literal["supports", "contradicts", "inconclusive"]
    reference_url: str = Field(min_length=1, max_length=2048)
    claim_text: str = Field(min_length=1, max_length=1000)
    evidence_excerpt: str = Field(min_length=1, max_length=2000)
    rationale: str = Field(min_length=1, max_length=2000)


@router.get("/risk-reviews/{evaluation_id}")
def risk_reviews(evaluation_id: int = Path(..., gt=0), before_id: int | None = Query(None, gt=0),
                 admin: dict = Depends(require_admin)):
    try:
        return list_source_reviews(evaluation_id, before_id)
    except Exception:
        logger.exception("Source review lookup failed")
        raise HTTPException(status_code=500, detail="Failed to load source reviews")


@router.post("/risk-reviews/{evaluation_id}")
def add_risk_review(req: SourceReviewRequest, request: Request,
                    evaluation_id: int = Path(..., gt=0), admin: dict = Depends(require_admin)):
    try:
        result = store_source_review(evaluation_id, req.event_id, admin["id"], admin["username"],
                                     req.outcome, req.reference_url, req.claim_text,
                                     req.evidence_excerpt, req.rationale)
    except LookupError:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.exception("Source review persistence failed")
        raise HTTPException(status_code=500, detail="Failed to save source review")
    log_audit("NEWS_RISK_SOURCE_REVIEW", admin["username"], admin["id"],
              {"evaluation_id": evaluation_id, "event_id": req.event_id,
               "review_id": result["id"], "outcome": req.outcome},
              request.client.host if request.client else "unknown")
    return result


class NewsAISettingsRequest(BaseModel):
    model_config = {"extra": "forbid", "strict": True}

    risk_telegram_enabled: int | None = None
    min_confidence: int | None = None
    max_trades_per_day: int | None = None
    stop_atr_mult: float | None = None
    tp_r_scalp: float | None = None
    tp_r_intraday: float | None = None
    tp_r_swing: float | None = None
    poll_interval_seconds: int | None = None
    execution_poll_interval_seconds: int | None = None


@router.get("/settings")
def news_settings(admin: dict = Depends(require_admin)):
    """Effective News AI guardrails and whether they come from env defaults or an override."""
    try:
        return get_settings_detail()
    except Exception as e:
        logger.error("news_settings failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to load News AI settings")


@router.put("/settings")
def update_news_settings(req: NewsAISettingsRequest, request: Request, admin: dict = Depends(require_admin)):
    changes = req.model_dump(exclude_unset=True)
    try:
        set_settings(**changes, updated_by=admin["username"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("update_news_settings failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to update News AI settings")
    log_audit("NEWS_AI_SETTINGS_UPDATED", admin["username"], admin["id"],
              changes,
              request.client.host if request.client else "unknown")
    return news_settings(admin)


@router.delete("/settings")
def reset_news_settings(request: Request, admin: dict = Depends(require_admin)):
    """Remove the override; workers fall back to the env/config defaults."""
    try:
        reset_settings()
    except Exception as e:
        logger.error("reset_news_settings failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to reset News AI settings")
    log_audit("NEWS_AI_SETTINGS_RESET", admin["username"], admin["id"], {},
              request.client.host if request.client else "unknown")
    return news_settings(admin)


@router.post("/signals/{signal_id}/dismiss")
def dismiss_signal(request: Request, signal_id: int = Path(..., gt=0)):
    """Finalize a pending signal as dismissed so the execution worker never trades it."""
    try:
        outcome = dismiss_news_signal(signal_id)
    except Exception as e:
        logger.error("dismiss_signal failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to dismiss signal")
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="Signal not found")
    if outcome == "already_final":
        raise HTTPException(status_code=409, detail="Signal was already acted on or dismissed")
    if outcome == "in_progress":
        raise HTTPException(status_code=409, detail="Signal is being processed right now. Try again shortly.")
    user = getattr(request.state, "user", {}) or {}
    log_audit("NEWS_SIGNAL_DISMISSED", str(user.get("username", "unknown")), user.get("id"),
              {"signal_id": signal_id}, request.client.host if request.client else "unknown")
    return {"status": "dismissed", "id": signal_id}
