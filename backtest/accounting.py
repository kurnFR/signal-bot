"""Canonical financial accounting primitives shared by backtest and paper trading.

All rates are decimal fractions (0.001 = 0.1%). Prices are quote-currency
units. The module intentionally contains no database or strategy logic so it
can be reused by the paper engine.
"""
from dataclasses import dataclass
import math
from typing import Iterable, Optional


def _require_finite(**values: float) -> None:
    """Reject NaN/inf before they can contaminate financial results."""
    for name, value in values.items():
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")


@dataclass(frozen=True)
class PositionSize:
    risk_amount: float
    stop_distance: float
    quantity: float
    notional: float


def calculate_position_size(
    equity: float,
    risk_pct: float,
    entry_price: float,
    stop_price: float,
) -> PositionSize:
    """Size a position so the modeled stop loss risks exactly risk_pct of equity."""
    _require_finite(equity=equity, risk_pct=risk_pct, entry_price=entry_price, stop_price=stop_price)
    if equity <= 0:
        raise ValueError("equity must be positive")
    if risk_pct <= 0:
        raise ValueError("risk_pct must be positive")
    if entry_price <= 0 or stop_price <= 0:
        raise ValueError("entry_price and stop_price must be positive")

    stop_distance = abs(entry_price - stop_price)
    if stop_distance <= 0:
        raise ValueError("entry_price and stop_price must differ")

    risk_amount = equity * (risk_pct / 100.0)
    quantity = risk_amount / stop_distance
    notional = quantity * entry_price
    _require_finite(risk_amount=risk_amount, quantity=quantity, notional=notional)
    return PositionSize(
        risk_amount=risk_amount,
        stop_distance=stop_distance,
        quantity=quantity,
        notional=notional,
    )


def apply_entry_slippage(price: float, direction: str, slippage_pct: float) -> float:
    _require_finite(price=price, slippage_pct=slippage_pct)
    if price <= 0 or slippage_pct < 0 or slippage_pct >= 1:
        raise ValueError("invalid price/slippage")
    if direction == "LONG":
        return price * (1 + slippage_pct)
    if direction == "SHORT":
        return price * (1 - slippage_pct)
    raise ValueError("direction must be LONG or SHORT")


def apply_exit_slippage(price: float, direction: str, slippage_pct: float) -> float:
    _require_finite(price=price, slippage_pct=slippage_pct)
    if price <= 0 or slippage_pct < 0 or slippage_pct >= 1:
        raise ValueError("invalid price/slippage")
    if direction == "LONG":
        return price * (1 - slippage_pct)
    if direction == "SHORT":
        return price * (1 + slippage_pct)
    raise ValueError("direction must be LONG or SHORT")


def calculate_funding_cost(
    quantity: float,
    funding_events: Iterable[tuple[float, float]],
) -> float:
    """Calculate absolute funding cost from (mark_price, funding_rate) events.

    Positive funding rates are a cost for LONG positions and a receipt for
    SHORT positions. Negative rates reverse the direction. This helper returns
    the cost from the perspective of a LONG position; callers invert the sign
    for SHORT positions.
    """
    _require_finite(quantity=quantity)
    if quantity <= 0:
        raise ValueError("quantity must be positive")

    total = 0.0
    for mark_price, funding_rate in funding_events:
        _require_finite(mark_price=mark_price, funding_rate=funding_rate)
        if mark_price <= 0:
            raise ValueError("funding mark price must be positive")
        total += mark_price * quantity * funding_rate
        _require_finite(total=total)
    return total



def resolve_stop_target_exit(
    direction: str,
    bar_open: float,
    bar_high: float,
    bar_low: float,
    stop_price: float,
    target_price: float,
) -> tuple[float, str] | None:
    """Resolve a fixed stop/target against one OHLC bar with gap-aware fills.

    A stop or target crossed by the opening gap fills at the open. Intrabar
    touches fill at the order price. If both levels are touched after an open
    between them, stop-loss wins conservatively.
    """
    _require_finite(
        bar_open=bar_open,
        bar_high=bar_high,
        bar_low=bar_low,
        stop_price=stop_price,
        target_price=target_price,
    )
    if min(bar_open, bar_high, bar_low) <= 0:
        raise ValueError("bar prices must be positive")
    # Strategy ATR stops/targets can mathematically fall at or below zero
    # when volatility is extreme relative to price. Such an order level is
    # unreachable on a positive-price market; keep it as a finite threshold
    # rather than failing the entire backtest.
    if bar_high < max(bar_open, bar_low) or bar_low > min(bar_open, bar_high):
        raise ValueError("invalid OHLC range")
    if direction == "LONG":
        if stop_price >= target_price:
            raise ValueError("LONG stop must be below target")
        if bar_open <= stop_price:
            return float(bar_open), "SL"
        if bar_open >= target_price:
            return float(bar_open), "TP"
        if bar_low <= stop_price:
            return float(stop_price), "SL"
        if bar_high >= target_price:
            return float(target_price), "TP"
        return None
    if direction == "SHORT":
        if stop_price <= target_price:
            raise ValueError("SHORT stop must be above target")
        if bar_open >= stop_price:
            return float(bar_open), "SL"
        if bar_open <= target_price:
            return float(bar_open), "TP"
        if bar_high >= stop_price:
            return float(stop_price), "SL"
        if bar_low <= target_price:
            return float(target_price), "TP"
        return None
    raise ValueError("direction must be LONG or SHORT")


def calculate_trade_accounting(
    direction: str,
    quantity: float,
    entry_price: float,
    exit_price: float,
    fee_pct: float,
    entry_slippage_pct: float = 0.0,
    exit_slippage_pct: Optional[float] = None,
    stop_price: Optional[float] = None,
    funding_cost: float = 0.0,
) -> dict:
    """Return gross/net P&L and R using one cost-aware formula.

    `funding_cost` is an absolute quote-currency amount. Positive means a cost
    paid by the position; negative means funding received.
    """
    _require_finite(quantity=quantity, entry_price=entry_price, exit_price=exit_price,
                    fee_pct=fee_pct, entry_slippage_pct=entry_slippage_pct,
                    funding_cost=funding_cost)
    if stop_price is not None:
        _require_finite(stop_price=stop_price)
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    if fee_pct >= 1:
        raise ValueError("fee_pct must be less than one")
    if fee_pct < 0 or entry_slippage_pct < 0:
        raise ValueError("cost rates cannot be negative")
    if exit_slippage_pct is None:
        exit_slippage_pct = entry_slippage_pct
    _require_finite(exit_slippage_pct=exit_slippage_pct)
    if exit_slippage_pct < 0 or exit_slippage_pct >= 1:
        raise ValueError("exit slippage must be in [0, 1)")

    entry_exec = apply_entry_slippage(entry_price, direction, entry_slippage_pct)
    exit_exec = apply_exit_slippage(exit_price, direction, exit_slippage_pct)

    if direction == "LONG":
        gross_pnl = (exit_exec - entry_exec) * quantity
    elif direction == "SHORT":
        gross_pnl = (entry_exec - exit_exec) * quantity
    else:
        raise ValueError("direction must be LONG or SHORT")

    entry_notional = entry_exec * quantity
    exit_notional = exit_exec * quantity
    fees = (entry_notional + exit_notional) * fee_pct
    net_pnl = gross_pnl - fees - funding_cost
    _require_finite(gross_pnl=gross_pnl, entry_notional=entry_notional,
                    exit_notional=exit_notional, fees=fees, net_pnl=net_pnl)

    risk_amount = None
    r_multiple = None
    if stop_price is not None:
        # Paper sizes on the filled entry. The same order must have the same
        # initial risk whether entry slippage is applied here or at fill time.
        risk_amount = abs(entry_exec - stop_price) * quantity
        _require_finite(risk_amount=risk_amount)
        if risk_amount > 0:
            r_multiple = net_pnl / risk_amount
            _require_finite(r_multiple=r_multiple)

    return_pct = (net_pnl / entry_notional * 100.0) if entry_notional else None
    if return_pct is not None:
        _require_finite(return_pct=return_pct)

    return {
        "entry_exec_price": entry_exec,
        "exit_exec_price": exit_exec,
        "gross_pnl": gross_pnl,
        "fees": fees,
        "funding_cost": funding_cost,
        "net_pnl": net_pnl,
        "risk_amount": risk_amount,
        "r_multiple": r_multiple,
        "return_pct_on_entry_notional": return_pct,
    }
