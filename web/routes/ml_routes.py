"""
API Router for Machine Learning Strategy Tournaments & Forecasting.
Connects the ML research pipeline with the Web Dashboard and Paper Trading Engine.
"""
from __future__ import annotations

import json
import logging
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, Depends, HTTPException, BackgroundTasks, Request
from fastapi import Path as ApiPath
from pydantic import BaseModel, Field, field_validator, model_validator

from db.db import get_pool
from ml.artifacts import (
    CURRENT_EVALUATION_PROTOCOL_VERSION,
    paper_eligibility_report,
    read_model_manifest_file,
)
from ml.run_real_experiment import run_real_experiment
from ml.dataset import TARGET_TYPES
from ml.generator_artifacts import list_generator_artifacts
from backtest.strategies import STRATEGIES
from paper.engine import set_paper_config, sync_and_evaluate_paper_trading
from notifications.telegram_notifier import send_telegram_message
from web.auth import log_audit, require_admin
from web.route_audit import audit

router = APIRouter(prefix="/api/ml", tags=["machine-learning"])
logger = logging.getLogger("web.ml_routes")

ML_RESULTS_DIR = Path("ml_results")
ML_MODELS_DIR = Path("ml_models")


VALID_ML_TIMEFRAMES = {
    "1m", "3m", "5m", "15m", "30m",
    "1h", "2h", "4h", "6h", "8h", "12h",
    "1d", "3d", "1w", "1M",
}
SUPPORTED_ML_MODELS = {"logistic_regression", "random_forest", "hist_gradient_boosting"}
SUPPORTED_EXPERIMENT_MODELS = SUPPORTED_ML_MODELS | {"all", "tournament"}


class MLBaseRequest(BaseModel):
    symbol: str = Field("BTCUSDT", min_length=1, max_length=24)
    market: str = Field("spot", min_length=1, max_length=10)
    timeframe: str = Field("1h", min_length=1, max_length=5)

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,20}", normalized):
            raise ValueError("symbol must contain 2-20 ASCII letters or digits")
        return normalized

    @field_validator("market")
    @classmethod
    def validate_market(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"spot", "futures"}:
            raise ValueError("market must be spot or futures")
        return normalized

    @field_validator("timeframe")
    @classmethod
    def validate_timeframe(cls, value: str) -> str:
        normalized = value.strip()
        if normalized not in VALID_ML_TIMEFRAMES:
            raise ValueError("timeframe is unsupported")
        return normalized


class MLStrategyRequest(MLBaseRequest):
    strategy_name: str = Field("trend_ema_v1", min_length=1, max_length=50)

    @field_validator("strategy_name")
    @classmethod
    def validate_strategy_name(cls, value: str) -> str:
        normalized = value.strip()
        if normalized not in STRATEGIES:
            raise ValueError("strategy_name must identify a registered strategy")
        return normalized


class RunExperimentRequest(MLStrategyRequest):
    model_type: str = Field("all", min_length=1, max_length=30)
    target_type: str = Field("binary_positive_r", min_length=1, max_length=40)
    min_validation_trades: int = Field(5, ge=1, le=100)

    @field_validator("model_type")
    @classmethod
    def validate_model_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in SUPPORTED_EXPERIMENT_MODELS:
            raise ValueError("model_type is unsupported")
        return normalized

    @field_validator("target_type")
    @classmethod
    def validate_target_type(cls, value: str) -> str:
        normalized = value.strip()
        if normalized not in TARGET_TYPES:
            raise ValueError("target_type is unsupported")
        return normalized


class RunGeneratorExperimentRequest(MLBaseRequest):
    """Parameters for the independent signal-generator research pipeline."""
    model_config = {"extra": "forbid"}
    model_type: str = Field("hist_gradient_boosting", min_length=1, max_length=30)
    min_net_return: float = Field(0.0, ge=0, le=1)
    min_validation_trades: int = Field(10, ge=1, le=500)
    train_fraction: float = Field(0.60, gt=0.1, lt=0.9)
    validation_fraction: float = Field(0.20, gt=0.05, lt=0.5)
    stop_atr_multiple: float = Field(1.5, gt=0, le=20)
    risk_reward_ratio: float = Field(2.0, gt=0, le=20)
    max_hold_bars: int = Field(72, ge=1, le=1000)
    seed: int = Field(42, ge=0, le=2147483647)

    @field_validator("model_type")
    @classmethod
    def validate_model_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in SUPPORTED_ML_MODELS:
            raise ValueError("model_type is unsupported")
        return normalized

    @field_validator(
        "min_net_return", "train_fraction",
        "validation_fraction", "stop_atr_multiple", "risk_reward_ratio",
    )
    @classmethod
    def validate_finite_generator_parameters(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("generator numeric parameters must be finite")
        return value

    @model_validator(mode="after")
    def validate_split_fractions(self):
        if self.train_fraction + self.validation_fraction >= 1.0:
            raise ValueError("train_fraction + validation_fraction must be less than one")
        return self




_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}\Z")
_EXPERIMENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}\Z")
_RESERVED_MODEL_STORE_STEMS = frozenset({"retraining_registry", "retraining_state"})


def _resolve_store_json_path(
    base_dir: Path,
    item_id: str,
    pattern: re.Pattern[str],
    id_label: str,
    *,
    escape_status: int,
    escape_detail: str,
    missing_detail: str,
    reserved_stems: frozenset[str] = frozenset(),
) -> Path:
    """Validate an artifact identifier and resolve its JSON path without following symlinks."""
    if not pattern.fullmatch(item_id) or ".." in item_id:
        raise HTTPException(status_code=422, detail=f"Invalid {id_label}")
    if item_id in reserved_stems:
        raise HTTPException(status_code=404, detail=missing_detail)
    root = base_dir.resolve()
    raw_path = root / f"{item_id}.json"
    if raw_path.is_symlink():
        raise HTTPException(status_code=escape_status, detail=escape_detail)
    resolved = raw_path.resolve()
    if resolved.parent != root:
        raise HTTPException(status_code=escape_status, detail=escape_detail)
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail=missing_detail)
    return resolved


def _finite_response(value):
    """Represent undefined/unbounded metrics as JSON null in dashboard responses."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _finite_response(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_finite_response(item) for item in value]
    return value


def _test_trading_metrics(metrics):
    if not isinstance(metrics, dict):
        return {}
    trading = metrics.get("trading", metrics)
    if not isinstance(trading, dict):
        return {}
    counts = [trading[key] for key in ("trade_count", "selected_trades", "total_trades")
              if trading.get(key) is not None]
    count = None
    if counts and all(type(n) is int and n >= 0 and n == counts[0] for n in counts):
        count = counts[0]
    return {**metrics, **trading, "trade_count": count}


def _number_in_range(value, low=-math.inf, high=math.inf):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def _normalize_experiment_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    """Expose stable dashboard aliases for current and legacy experiment files."""
    if not isinstance(data, dict):
        raise ValueError("Experiment result must be a JSON object")
    normalized = _finite_response(data)
    experiment = normalized.get("experiment")
    if not isinstance(experiment, dict):
        return normalized

    experiment = dict(experiment)
    baseline_test = experiment.get("baseline_test_metrics")
    if not isinstance(baseline_test, dict):
        baseline = experiment.get("baseline_metrics")
        baseline_test = baseline.get("test", baseline) if isinstance(baseline, dict) else {}
    experiment["baseline_test_metrics"] = _test_trading_metrics(baseline_test)
    ml_test = _test_trading_metrics(experiment.get("ml_test_metrics"))
    if not ml_test.get("trade_count"):
        ml_test["win_rate_pct"] = None
    experiment["ml_test_metrics"] = ml_test

    diagnostics = experiment.get("probability_diagnostics")
    if not isinstance(diagnostics, dict):
        validation = experiment.get("ml_validation_metrics")
        diagnostics = (
            validation.get("probability_diagnostics")
            if isinstance(validation, dict) else {}
        )
    experiment["probability_diagnostics"] = (
        diagnostics if isinstance(diagnostics, dict) else {}
    )

    if not experiment.get("market") and isinstance(normalized.get("market"), str):
        experiment["market"] = normalized["market"]
    if not normalized.get("experiment_id") and isinstance(experiment.get("experiment_id"), str):
        normalized["experiment_id"] = experiment["experiment_id"]
    normalized["experiment"] = experiment
    return normalized


class DeployMLToPaperRequest(BaseModel):
    # Restricted charset: the id is used to build a filesystem path.
    model_id: str = Field(..., max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
    allocated_capital: float = Field(5000.0, ge=100.0)
    risk_per_trade_pct: float = Field(1.0, ge=0.1, le=10.0)
    send_telegram: bool = Field(False)


@router.get("/experiments")
def list_experiments() -> Dict[str, Any]:
    """List completed ML tournaments without following external JSON symlinks."""
    results_root = ML_RESULTS_DIR.resolve()
    if not results_root.is_dir():
        return {"experiments": []}

    safe_result_files = []
    for candidate in results_root.glob("*.json"):
        try:
            resolved = candidate.resolve(strict=True)
            if resolved.parent != results_root or not resolved.is_file():
                logger.warning("Skipping experiment file outside results directory: %s", candidate.name)
                continue
            safe_result_files.append(resolved)
        except (OSError, RuntimeError):
            logger.warning("Skipping unresolved experiment file: %s", candidate.name)

    results: List[Dict[str, Any]] = []
    for file in sorted(safe_result_files, key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            data = _normalize_experiment_payload(json.loads(file.read_text(encoding="utf-8")))
            exp = data.get("experiment", {})
            winner = data.get("winner", {})
            ml_test = exp.get("ml_test_metrics", {})
            base_test = exp.get("baseline_test_metrics", {})
            diagnostics = exp.get("probability_diagnostics", {})

            # Only publish comparable, observed OOS results. Historical files
            # stay available through the detail endpoint, including zero-trade runs.
            if (exp.get("market") not in ("spot", "futures")
                    or data.get("market") not in (None, exp["market"])
                    or not ml_test.get("trade_count")
                    or not _number_in_range(ml_test.get("win_rate_pct"), 0, 100)
                    or not _number_in_range(ml_test.get("total_outcome_r"))
                    or not _number_in_range(base_test.get("total_outcome_r"))
                    or not _number_in_range(exp.get("threshold"), 0, 1)):
                continue

            summary = {
                "experiment_id": data.get("experiment_id", file.stem),
                "symbol": exp.get("symbol", "N/A"),
                "market": exp["market"],
                "timeframe": exp.get("timeframe", "N/A"),
                "strategy": exp.get("base_strategy", "N/A"),
                "winner_model": winner.get("model_type", "N/A"),
                "threshold": exp.get("threshold"),
                "roc_auc": diagnostics.get("roc_auc"),
                "brier_score": diagnostics.get("brier_score"),
                "baseline_test_r": base_test.get("total_outcome_r"),
                "baseline_test_win_rate": (base_test.get("win_rate_pct")
                    if _number_in_range(base_test.get("win_rate_pct"), 0, 100) else None),
                "ml_test_r": ml_test.get("total_outcome_r"),
                "ml_test_win_rate": ml_test.get("win_rate_pct"),
                "ml_test_trades": ml_test.get("trade_count"),
                "dataset_rows": data.get("dataset_rows", 0),
                "file_mtime": file.stat().st_mtime,
            }
            results.append(summary)
        except Exception as exc:
            logger.warning("Error reading experiment file %s (%s)", file.name, type(exc).__name__)

    return {"experiments": results}


@router.get("/experiments/{experiment_id}")
def get_experiment_details(experiment_id: str) -> Dict[str, Any]:
    """Retrieve the full JSON result for an ML tournament."""
    if not _EXPERIMENT_ID_RE.fullmatch(experiment_id) or ".." in experiment_id:
        raise HTTPException(status_code=422, detail="Invalid experiment_id")
    results_root = ML_RESULTS_DIR.resolve()
    file_path = (results_root / f"{experiment_id}.json").resolve()
    if file_path.parent != results_root:
        raise HTTPException(status_code=422, detail="Invalid experiment_id path")
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail=f"Experiment '{experiment_id}' not found")

    try:
        data = _normalize_experiment_payload(json.loads(file_path.read_text(encoding="utf-8")))
        return data
    except Exception as exc:
        logger.warning("Failed to parse experiment data %s (%s)", file_path.name, type(exc).__name__)
        raise HTTPException(status_code=500, detail="Failed to parse experiment data")


def _active_paper_deployments_for_models(model_ids: List[str]) -> List[int]:
    """Return active paper_configs IDs referencing any of the given model IDs."""
    cleaned = [m.strip() for m in model_ids if isinstance(m, str) and m.strip()]
    if not cleaned:
        return []
    placeholders = ", ".join(["%s"] * len(cleaned))
    conn = get_pool().get_connection()
    cur = None
    try:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT id FROM paper_configs
            WHERE is_active = 1
              AND archived_at IS NULL
              AND (ml_model_id IN ({placeholders}) OR ml_generator_model_id IN ({placeholders}))
            ORDER BY id ASC
            """,
            tuple(cleaned + cleaned),
        )
        return [int(row[0]) for row in cur.fetchall()]
    finally:
        if cur is not None:
            cur.close()
        conn.close()


@router.delete("/experiments/{experiment_id}")
def delete_experiment(experiment_id: str, request: Request, admin: dict = Depends(require_admin)) -> Dict[str, Any]:
    """Admin-only: delete a saved ML experiment JSON if no active deployment references its models."""
    file_path = _resolve_store_json_path(
        ML_RESULTS_DIR,
        experiment_id,
        _EXPERIMENT_ID_RE,
        "experiment_id",
        escape_status=422,
        escape_detail="Invalid experiment_id path",
        missing_detail=f"Experiment '{experiment_id}' not found",
    )

    models_root = ML_MODELS_DIR.resolve()
    linked_model_ids: List[str] = []
    if models_root.is_dir():
        for candidate in models_root.glob("*.json"):
            try:
                resolved = candidate.resolve(strict=True)
                if resolved.parent != models_root or not resolved.is_file():
                    continue
                if candidate.name in {"retraining_registry.json", "retraining_state.json"} or candidate.name.startswith("."):
                    continue
                manifest = read_model_manifest_file(resolved)
                if isinstance(manifest, dict) and manifest.get("experiment_id") == experiment_id:
                    mid = manifest.get("model_id") or resolved.stem
                    if isinstance(mid, str) and mid.strip():
                        linked_model_ids.append(mid.strip())
            except Exception:
                continue

    try:
        exp_payload = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(exp_payload, dict):
            for candidate_mid in (
                exp_payload.get("model_id"),
                (exp_payload.get("winner") or {}).get("model_id")
                if isinstance(exp_payload.get("winner"), dict) else None,
            ):
                if isinstance(candidate_mid, str) and candidate_mid.strip():
                    linked_model_ids.append(candidate_mid.strip())
    except Exception:
        pass
    linked_model_ids = list(dict.fromkeys(linked_model_ids))

    active_ids = _active_paper_deployments_for_models(linked_model_ids)
    if active_ids:
        raise HTTPException(
            status_code=409,
            detail=f"Experiment '{experiment_id}' has model(s) referenced by active paper deployment(s): {active_ids}",
        )

    file_path.unlink()
    client_ip = request.client.host if request.client else "unknown"
    log_audit(
        "ML_EXPERIMENT_DELETE",
        admin["username"],
        admin["id"],
        {"experiment_id": experiment_id},
        client_ip,
    )
    return {"status": "deleted", "experiment_id": experiment_id}


@router.get("/models")
def list_saved_models() -> Dict[str, Any]:
    """List trained model artifacts eligible for paper trading."""
    models_root = ML_MODELS_DIR.resolve()
    if not models_root.is_dir():
        return {"models": []}

    safe_manifest_files = []
    for candidate in models_root.glob("*.json"):
        try:
            resolved = candidate.resolve(strict=True)
            if resolved.parent != models_root or not resolved.is_file():
                logger.warning("Skipping model manifest outside model directory: %s", candidate.name)
                continue
            if candidate.name in {"retraining_registry.json", "retraining_state.json"} or candidate.name.startswith("."):
                continue
            safe_manifest_files.append(resolved)
        except (OSError, RuntimeError):
            logger.warning("Skipping unresolved model manifest: %s", candidate.name)

    models: List[Dict[str, Any]] = []
    for safe_manifest in sorted(safe_manifest_files, key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            data = read_model_manifest_file(safe_manifest)
            if not isinstance(data, dict):
                continue
            model_id = data.get("model_id")
            if not isinstance(model_id, str) or not model_id.strip():
                logger.debug("Skipping JSON without valid model_id: %s", safe_manifest.name)
                continue
            if data.get("task_type") == "signal_generator_v1":
                continue
            joblib_file = (models_root / f"{safe_manifest.stem}.joblib").resolve()
            data["has_weights"] = joblib_file.parent == models_root and joblib_file.is_file()
            report = paper_eligibility_report(test_metrics=data.get("test_metrics") or {})
            reasons = list(report["reasons"])
            if not data.get("eligible_for_paper"):
                reasons.append("manifest is not flagged eligible_for_paper")
            if data.get("evaluation_protocol_version") != CURRENT_EVALUATION_PROTOCOL_VERSION:
                reasons.append("model was not evaluated with the current purged exit-time protocol")
            if not data["has_weights"]:
                reasons.append("model weights (.joblib) are missing")
            data["eligibility"] = {"eligible": not reasons, "reasons": reasons}
            models.append(_finite_response(data))
        except Exception as exc:
            logger.warning("Failed to parse model manifest %s (%s)", safe_manifest.name, type(exc).__name__)

    return {"models": models}


@router.get("/models/{model_id}")
def get_saved_model(model_id: str) -> Dict[str, Any]:
    """Retrieve detailed metadata and eligibility report for a single model artifact."""
    if not _MODEL_ID_RE.match(model_id) or ".." in model_id:
        raise HTTPException(status_code=422, detail="Invalid model_id")
    models_root = ML_MODELS_DIR.resolve()
    manifest_path = (models_root / f"{model_id}.json").resolve()
    if manifest_path.parent != models_root:
        raise HTTPException(status_code=409, detail="Model manifest must resolve inside ml_models/")
    if not manifest_path.is_file():
        raise HTTPException(status_code=404, detail=f"ML model manifest '{model_id}' not found in ml_models/")
    try:
        data = read_model_manifest_file(manifest_path)
    except Exception as exc:
        logger.warning("Failed to parse model manifest %s (%s)", manifest_path.name, type(exc).__name__)
        raise HTTPException(status_code=500, detail="Failed to parse model manifest")
    if not isinstance(data, dict):
        raise HTTPException(status_code=500, detail="Corrupted model manifest payload")

    joblib_file = (models_root / f"{model_id}.joblib").resolve()
    data["has_weights"] = joblib_file.parent == models_root and joblib_file.is_file()
    report = paper_eligibility_report(test_metrics=data.get("test_metrics") or {})
    reasons = list(report["reasons"])
    if not data.get("eligible_for_paper"):
        reasons.append("manifest is not flagged eligible_for_paper")
    if data.get("evaluation_protocol_version") != CURRENT_EVALUATION_PROTOCOL_VERSION:
        reasons.append("model was not evaluated with the current purged exit-time protocol")
    if not data["has_weights"]:
        reasons.append("model weights (.joblib) are missing")
    data["eligibility"] = {"eligible": not reasons, "reasons": reasons}
    return {"model": _finite_response(data)}


@router.delete("/models/{model_id}")
def delete_saved_model(model_id: str, request: Request, admin: dict = Depends(require_admin)) -> Dict[str, Any]:
    """Admin-only: delete a saved ML model manifest and weights if not referenced by an active deployment."""
    manifest_path = _resolve_store_json_path(
        ML_MODELS_DIR,
        model_id,
        _MODEL_ID_RE,
        "model_id",
        escape_status=409,
        escape_detail="Model manifest must resolve inside ml_models/",
        missing_detail=f"ML model manifest '{model_id}' not found in ml_models/",
        reserved_stems=_RESERVED_MODEL_STORE_STEMS,
    )
    models_root = ML_MODELS_DIR.resolve()
    raw_joblib = models_root / f"{model_id}.joblib"
    if raw_joblib.is_symlink():
        raise HTTPException(status_code=409, detail="Model weights must resolve inside ml_models/")
    joblib_file = raw_joblib.resolve()
    if joblib_file.parent != models_root:
        raise HTTPException(status_code=409, detail="Model weights must resolve inside ml_models/")

    active_ids = _active_paper_deployments_for_models([model_id])
    if active_ids:
        raise HTTPException(
            status_code=409,
            detail=f"Model '{model_id}' is referenced by active paper deployment(s): {active_ids}",
        )

    deleted_weights = False
    if joblib_file.is_file():
        joblib_file.unlink()
        deleted_weights = True
    manifest_path.unlink()

    client_ip = request.client.host if request.client else "unknown"
    log_audit(
        "ML_MODEL_DELETE",
        admin["username"],
        admin["id"],
        {"model_id": model_id, "deleted_weights": deleted_weights},
        client_ip,
    )
    return {"status": "deleted", "model_id": model_id, "deleted_weights": deleted_weights}


@router.get("/generator-models")
def list_saved_generator_models() -> Dict[str, Any]:
    """List only typed independent generator artifacts for the paper selector."""
    try:
        return {"models": list_generator_artifacts(ML_MODELS_DIR)}
    except Exception as exc:
        logger.error("Unable to list generator models (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Unable to list ML generator models")


@router.post("/run-experiment")
def trigger_experiment(req: RunExperimentRequest):
    """Executes an execution-aware ML tournament synchronously or in background."""
    try:
        result_path = run_real_experiment(
            symbol=req.symbol.strip().upper(),
            market=req.market.strip().lower(),
            timeframe=req.timeframe.strip(),
            strategy_name=req.strategy_name.strip(),
            model_type=req.model_type.strip().lower(),
            target_type=req.target_type.strip(),
            min_validation_trades=req.min_validation_trades,
        )
        data = _normalize_experiment_payload(json.loads(result_path.read_text(encoding="utf-8")))
        return {
            "status": "success",
            "experiment_id": data.get("experiment_id"),
            "result": data,
        }
    except Exception as exc:
        logger.error("ML experiment execution failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="ML experiment execution failed; check server logs for diagnostics")


@router.post("/generator/run-experiment")
def trigger_generator_experiment(req: RunGeneratorExperimentRequest):
    """Train one independent generator and persist its typed research artifact.

    This endpoint intentionally does not activate paper trading or send
    Telegram notifications. It is separate from the legacy filter tournament.
    """
    try:
        from config import BACKTEST_FEE_PCT, BACKTEST_SLIPPAGE_PCT
        from db.db import fetch_ohlcv_with_features_df
        from ml.dataset import SHARED_FEATURE_COLUMNS
        from ml.generator_experiment import run_generator_experiment

        feature_frame = fetch_ohlcv_with_features_df(
            req.symbol, req.market, req.timeframe, closed_only=True
        )
        required_candles = max(
            100,
            math.ceil(
                (req.min_validation_trades + req.max_hold_bars)
                / req.validation_fraction
            ) + req.max_hold_bars + 1,
        )
        if feature_frame is None or len(feature_frame) < required_candles:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"At least {required_candles} closed candles with shared features are required "
                    "for the configured max holding period, chronological purge, and validation trade floor."
                ),
            )

        label_config = {
            "fee_rate": BACKTEST_FEE_PCT,
            "slippage_rate": BACKTEST_SLIPPAGE_PCT,
            "min_net_return": req.min_net_return,
        }
        strategy_params = {
            "symbol": req.symbol,
            "market": req.market,
            "timeframe": req.timeframe,
            "ML_GENERATOR_STOP_ATR_MULT": req.stop_atr_multiple,
            "ML_GENERATOR_RISK_REWARD_RATIO": req.risk_reward_ratio,
            "BACKTEST_FEE_PCT": BACKTEST_FEE_PCT,
            "BACKTEST_SLIPPAGE_PCT": BACKTEST_SLIPPAGE_PCT,
            "BACKTEST_MAX_HOLD_BARS": req.max_hold_bars,
        }
        result = run_generator_experiment(
            feature_frame,
            model_type=req.model_type,
            feature_columns=SHARED_FEATURE_COLUMNS,
            label_config=label_config,
            strategy_params=strategy_params,
            train_fraction=req.train_fraction,
            validation_fraction=req.validation_fraction,
            min_validation_trades=req.min_validation_trades,
            seed=req.seed,
            artifact_dir=ML_MODELS_DIR,
        )
        artifact = result.artifact
        return {
            "status": "success",
            "model_id": artifact.model_id,
            "task_type": artifact.task_type,
            "eligible_for_paper": artifact.eligible_for_paper,
            "decision_policy": artifact.decision_policy,
            "dataset_rows": result.dataset_rows,
            "train_rows": result.train_rows,
            "validation_rows": result.validation_rows,
            "test_rows": result.test_rows,
            "validation_metrics": result.validation_metrics,
            "test_metrics": result.test_metrics,
            "message": (
                "Generator model saved and eligible for paper review."
                if artifact.eligible_for_paper
                else "Generator model saved as research-only; untouched canonical test did not pass paper eligibility."
            ),
        }
    except HTTPException:
        raise
    except ValueError as exc:
        logger.info("Generator experiment rejected (%s)", type(exc).__name__)
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.error("Generator experiment failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Generator experiment failed; check server logs for diagnostics",
        )


@router.post("/deploy-to-paper")
def deploy_ml_model_to_paper(req: DeployMLToPaperRequest, request: Request = None):
    """Deploys a trained ML Model as an active filter in Live Paper Trading."""
    if not _MODEL_ID_RE.match(req.model_id) or ".." in req.model_id:
        raise HTTPException(status_code=422, detail="Invalid model_id")
    models_root = ML_MODELS_DIR.resolve()
    manifest_path = (models_root / f"{req.model_id}.json").resolve()
    if manifest_path.parent != models_root:
        raise HTTPException(status_code=409, detail="Model manifest must resolve inside ml_models/")
    if not manifest_path.is_file():
        raise HTTPException(status_code=404, detail=f"ML model manifest '{req.model_id}' not found in ml_models/")

    try:
        manifest = read_model_manifest_file(manifest_path)
    except Exception as exc:
        logger.warning("Failed to parse model manifest %s (%s)", manifest_path.name, type(exc).__name__)
        raise HTTPException(status_code=500, detail="Failed to parse model manifest")

    if manifest.get("model_id") != req.model_id:
        raise HTTPException(status_code=409, detail="Model manifest ID does not match the requested model ID")

    # Promotion gate: re-evaluate from the stored untouched-test metrics instead of
    # trusting the manifest flag alone (manifests are plain, editable JSON files).
    report = paper_eligibility_report(test_metrics=manifest.get("test_metrics") or {})
    if manifest.get("evaluation_protocol_version") != CURRENT_EVALUATION_PROTOCOL_VERSION:
        raise HTTPException(
            status_code=409,
            detail="Model must be re-evaluated with the current purged exit-time protocol before paper deployment",
        )
    if not manifest.get("eligible_for_paper") or not report["eligible"]:
        reasons = report["reasons"] or ["manifest is not flagged eligible_for_paper"]
        raise HTTPException(
            status_code=409,
            detail="Model is not eligible for paper trading: " + "; ".join(reasons),
        )
    weights_path = (models_root / f"{req.model_id}.joblib").resolve()
    if weights_path.parent != models_root or not weights_path.is_file():
        raise HTTPException(status_code=409, detail="Model weights (.joblib) must be a regular file inside ml_models/; retrain before deploying")

    # Validate all manifest fields used by the activation and notification paths
    # before mutating paper configuration. Manifests are editable JSON files.
    strategy_params = manifest.get("strategy_params")
    strategy_name = manifest.get("base_strategy")
    try:
        threshold = float(manifest.get("threshold"))
    except (TypeError, ValueError, OverflowError):
        threshold = float("nan")
    if not math.isfinite(threshold) or not 0 < threshold < 1:
        raise HTTPException(status_code=409, detail="Model threshold must be a finite number strictly between 0 and 1")
    if not isinstance(strategy_params, dict):
        raise HTTPException(status_code=409, detail="Model strategy_params must be an object")
    if not isinstance(strategy_name, str) or strategy_name not in STRATEGIES:
        raise HTTPException(status_code=409, detail="Model base_strategy is missing or unsupported")
    symbol = strategy_params.get("symbol")
    market = strategy_params.get("market")
    timeframe = strategy_params.get("timeframe")
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z0-9]{2,30}", symbol):
        raise HTTPException(status_code=409, detail="Model symbol is missing or invalid")
    if not isinstance(market, str) or market not in {"spot", "futures"}:
        raise HTTPException(status_code=409, detail="Model market must be spot or futures")
    if not isinstance(timeframe, str) or timeframe not in {"15m", "1h", "4h", "1d"}:
        raise HTTPException(status_code=409, detail="Model timeframe is unsupported")

    try:
        # Update paper config with ml_model_id
        res = set_paper_config(
            symbol=symbol,
            market=market,
            timeframe=timeframe,
            strategy_name=strategy_name,
            is_active=True,
            allocated_capital=req.allocated_capital,
            risk_per_trade_pct=req.risk_per_trade_pct,
            ml_model_id=req.model_id,
            telegram_enabled=req.send_telegram,
            report_enabled=True,
        )

        telegram_status = None
        if req.send_telegram:
            try:
                msg = (
                    f"🧠 <b>AI/ML STRATEGY DEPLOYED TO PAPER TRADING!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━━\n"
                    f"🪙 <b>Pair:</b> <code>{symbol}</code> ({market.upper()})\n"
                    f"⏱ <b>Timeframe:</b> <code>{timeframe}</code>\n"
                    f"📈 <b>Base Strategy:</b> <code>{strategy_name}</code>\n"
                    f"🤖 <b>ML Filter Model:</b> <code>{manifest.get('model_type')}</code>\n"
                    f"🎯 <b>Probability Threshold:</b> <code>{threshold * 100:.1f}%</code>\n"
                    f"💼 <b>Capital:</b> ${req.allocated_capital:,.2f} | <b>Risk:</b> {req.risk_per_trade_pct:.1f}%\n"
                    f"━━━━━━━━━━━━━━━━━━━━━\n"
                    f"<i>Signals will only be executed if AI confidence exceeds threshold.</i>"
                )
                telegram_status = send_telegram_message(msg, max_retries=1)
            except Exception as e:
                logger.error("Deployment Telegram alert failed (%s)", type(e).__name__)
                telegram_status = {"success": False, "error": "Telegram deployment alert failed"}

        sync_res = sync_and_evaluate_paper_trading()
        audit(request, "ML_MODEL_DEPLOYED_TO_PAPER", {
            "model_id": req.model_id, "symbol": symbol, "timeframe": timeframe, "strategy_name": strategy_name,
            "config_id": res.get("id") if isinstance(res, dict) else None})

        return {
            "status": "success",
            "message": f"ML Model '{req.model_id}' successfully activated for {symbol} ({timeframe}) {strategy_name}.",
            "config": res,
            "paper_config": res,
            "telegram": telegram_status,
            "telegramAlert": telegram_status,
            "sync": sync_res,
        }
    except Exception as exc:
        logger.error("Failed to deploy ML model to paper (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="ML model deployment failed; check server logs for diagnostics")


# =====================================================================
# Continuous Online Retraining & Walk-Forward Inference (FreqAI/Qlib)
# =====================================================================

class RegisterRetrainRequest(MLStrategyRequest):
    model_type: str = Field("hist_gradient_boosting", min_length=1, max_length=30)

    @field_validator("model_type")
    @classmethod
    def validate_model_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in SUPPORTED_EXPERIMENT_MODELS:
            raise ValueError("model_type is unsupported")
        return normalized


@router.get("/retraining/status")
def get_continuous_retraining_status():
    """Retrieve status, schedule, and drift audit of online continuous retraining."""
    from ml.online_retrainer import get_retraining_status
    return get_retraining_status()


@router.post("/retraining/register")
def register_retrain_model(req: RegisterRetrainRequest, request: Request = None):
    """Register a strategy pipeline for continuous automated retraining."""
    from ml.online_retrainer import register_model_for_retraining
    result = register_model_for_retraining(
        symbol=req.symbol,
        market=req.market,
        timeframe=req.timeframe,
        strategy_name=req.strategy_name,
        model_type=req.model_type,
        auto_promote=False,
    )
    audit(request, "ML_RETRAINING_MODEL_REGISTERED", {
        "symbol": req.symbol, "market": req.market, "timeframe": req.timeframe,
        "strategy_name": req.strategy_name, "model_type": req.model_type})
    return result


class RetrainingEnabledRequest(BaseModel):
    enabled: bool


@router.put("/retraining/enabled")
def set_retraining_subsystem_enabled(req: RetrainingEnabledRequest, request: Request = None):
    """Enable/disable the whole continuous retraining subsystem."""
    from ml.online_retrainer import set_retraining_enabled
    enabled = set_retraining_enabled(req.enabled)
    audit(request, "ML_RETRAINING_SUBSYSTEM_SET", {"enabled": enabled})
    return {"status": "ok", "enabled": enabled}


@router.patch("/retraining/models/{key}")
def set_retraining_model_enabled(key: str = ApiPath(..., min_length=1, max_length=200),
                                 req: RetrainingEnabledRequest = Body(...), request: Request = None):
    """Pause/resume retraining for one registered model."""
    from ml.online_retrainer import set_model_retraining_enabled
    model = set_model_retraining_enabled(key, req.enabled)
    if model is None:
        raise HTTPException(status_code=404, detail="Registered model not found")
    audit(request, "ML_RETRAINING_MODEL_SET", {"key": key, "enabled": req.enabled})
    return {"status": "ok", "model": model}


@router.delete("/retraining/models/{key}")
def remove_retraining_model(key: str = ApiPath(..., min_length=1, max_length=200), request: Request = None):
    """Stop retraining a model and remove it from the registry (artifacts are kept)."""
    from ml.online_retrainer import unregister_model_for_retraining
    if not unregister_model_for_retraining(key):
        raise HTTPException(status_code=404, detail="Registered model not found")
    audit(request, "ML_RETRAINING_MODEL_REMOVED", {"key": key})
    return {"status": "ok", "key": key}


@router.post("/retraining/trigger")
def trigger_continuous_retraining(background_tasks: BackgroundTasks, force: bool = False, request: Request = None):
    """Trigger online retraining cycle across registered models."""
    from ml.online_retrainer import execute_retraining_cycle
    background_tasks.add_task(execute_retraining_cycle, force=force)
    audit(request, "ML_RETRAINING_TRIGGERED", {"force": force})
    return {
        "status": "queued",
        "message": "Continuous online retraining cycle started in background.",
    }


@router.post("/retraining/models/{key}/trigger")
def trigger_single_model_retraining(
    background_tasks: BackgroundTasks,
    key: str = ApiPath(..., min_length=1, max_length=200),
    force: bool = True,
    request: Request = None,
):
    """Trigger online retraining for a single active registered model."""
    from ml.online_retrainer import execute_retraining_cycle, get_registered_model
    subsystem_enabled, model = get_registered_model(key)
    if model is None:
        raise HTTPException(status_code=404, detail="Registered model not found")
    if not subsystem_enabled:
        raise HTTPException(status_code=409, detail="Continuous retraining subsystem is disabled")
    if model.get("enabled") is False:
        raise HTTPException(status_code=409, detail="Retraining is paused for this model")
    background_tasks.add_task(execute_retraining_cycle, force=force, model_key=key)
    audit(request, "ML_RETRAINING_TRIGGERED", {"key": key, "force": force})
    return {
        "status": "queued",
        "key": key,
        "message": f"Retraining queued for {key}.",
    }
