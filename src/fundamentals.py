"""Fundamental (financial-statement) scoring.

The technical screener answers "is the price trend healthy right now?".
This module answers the slower question a long-term holder cares about:
"is the underlying business profitable, growing, financially sound, and
not absurdly priced?".

Design notes
------------
* Every sub-score is 0-100 and explainable; reasons/risks are emitted as
  short English keys that the report generator translates, mirroring the
  existing screener convention.
* Missing data never counts as zero.  Available sub-scores are
  re-normalised and a ``coverage`` ratio (0-1) reports how much of the
  intended weight was actually observed, so callers can down-weight a
  score built on thin data instead of trusting it blindly.
* ETFs / funds have no single-company financial statements, so they are
  reported as ``not_applicable`` rather than penalised.
* Valuation bands are deliberately broad.  A P/E of 35 means something
  very different for a semiconductor leader than for a bank, so valuation
  is only 20% of the fundamental score and sector-relative comparison is
  left as a documented next step (see docs/fundamentals.md).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

# Sub-score weights inside the fundamental score (sum = 1.0).
SUBSCORE_WEIGHTS = {
    "profitability": 0.30,
    "growth": 0.25,
    "financial_health": 0.20,
    "valuation": 0.20,
    "shareholder_return": 0.05,
}

FUNDAMENTAL_COLUMNS = [
    "fundamental_score",
    "fundamental_coverage",
    "profitability_score",
    "growth_score",
    "financial_health_score",
    "valuation_score",
    "pe_ratio",
    "pb_ratio",
    "roe",
    "profit_margin",
    "operating_margin",
    "revenue_growth",
    "earnings_growth",
    "debt_to_equity",
    "current_ratio",
    "free_cash_flow",
    "dividend_yield",
    "fundamental_reason",
    "fundamental_risk",
]

_ETF_HINTS = ("etf", "fund", "index")


@dataclass
class FundamentalResult:
    score: float | None  # None when not applicable / no usable data
    coverage: float
    subscores: dict[str, float | None] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    status: str = "ok"  # ok | not_applicable | insufficient_data


def is_etf_like(sector: str | None, quote_type: str | None = None) -> bool:
    text = f"{sector or ''} {quote_type or ''}".strip().lower()
    return any(hint in text for hint in _ETF_HINTS)


def score_fundamentals(
    metrics: dict[str, Any],
    *,
    sector: str | None = None,
) -> FundamentalResult:
    """Score one ticker from a normalised metrics dict.

    Expected keys (all optional, ratios as fractions, e.g. ROE 0.25):
    pe_ratio, pb_ratio, roe, profit_margin, operating_margin,
    revenue_growth, earnings_growth, debt_to_equity (ratio, not %),
    current_ratio, free_cash_flow, dividend_yield, quote_type.
    """

    if is_etf_like(sector, _text(metrics.get("quote_type"))):
        return FundamentalResult(
            score=None,
            coverage=0.0,
            status="not_applicable",
            reasons=["ETF: company fundamentals not applicable"],
        )

    reasons: list[str] = []
    risks: list[str] = []
    subscores: dict[str, float | None] = {
        "profitability": _profitability(metrics, reasons, risks),
        "growth": _growth(metrics, reasons, risks),
        "financial_health": _financial_health(metrics, reasons, risks),
        "valuation": _valuation(metrics, reasons, risks),
        "shareholder_return": _shareholder_return(metrics, reasons),
    }

    observed_weight = sum(
        SUBSCORE_WEIGHTS[name] for name, value in subscores.items() if value is not None
    )
    if observed_weight == 0:
        return FundamentalResult(
            score=None,
            coverage=0.0,
            subscores=subscores,
            status="insufficient_data",
            risks=["fundamental data unavailable"],
        )

    score = (
        sum(
            SUBSCORE_WEIGHTS[name] * value
            for name, value in subscores.items()
            if value is not None
        )
        / observed_weight
    )
    return FundamentalResult(
        score=round(max(0.0, min(100.0, score)), 1),
        coverage=round(observed_weight, 2),
        subscores={k: (round(v, 1) if v is not None else None) for k, v in subscores.items()},
        reasons=reasons,
        risks=risks,
        status="ok" if observed_weight >= 0.4 else "insufficient_data",
    )


def combine_scores(
    technical_score: float,
    fundamental: FundamentalResult | None,
    settings: dict[str, Any] | None = None,
) -> tuple[int, str]:
    """Blend technical + fundamental scores into the headline 0-100 score.

    Default long-term weighting is 50/50.  The fundamental weight is scaled
    by data coverage, so a score built from one ratio cannot swing the
    result as much as a full financial-statement read.  ETFs and tickers
    without fundamental data keep their technical score unchanged.
    """

    scoring = (settings or {}).get("scoring", {}) if isinstance(settings, dict) else {}
    tech_weight = float(scoring.get("technical_weight", 0.5))
    fund_weight = float(scoring.get("fundamental_weight", 0.5))
    total_weight = tech_weight + fund_weight
    if total_weight <= 0:
        tech_weight, fund_weight, total_weight = 0.5, 0.5, 1.0
    tech_weight /= total_weight
    fund_weight /= total_weight

    if fundamental is None or fundamental.score is None:
        return int(round(max(0.0, min(100.0, technical_score)))), "technical only"

    effective_fund_weight = fund_weight * max(0.0, min(1.0, fundamental.coverage))
    effective_tech_weight = 1.0 - effective_fund_weight
    combined = effective_tech_weight * technical_score + effective_fund_weight * fundamental.score
    note = (
        f"technical {technical_score:.0f} x {effective_tech_weight:.2f} + "
        f"fundamental {fundamental.score:.0f} x {effective_fund_weight:.2f}"
    )
    return int(round(max(0.0, min(100.0, combined)))), note


# --------------------------------------------------------------------------
# Sub-scores.  Each returns None when none of its inputs are available.
# --------------------------------------------------------------------------

def _profitability(metrics, reasons, risks) -> float | None:
    parts: list[tuple[float, float]] = []  # (score, weight)
    roe = _num(metrics.get("roe"))
    if roe is not None:
        parts.append((_band(roe, [(-0.05, 5), (0.0, 25), (0.08, 50), (0.15, 75), (0.25, 95)]), 0.5))
        if roe >= 0.15:
            reasons.append("strong ROE")
        elif roe < 0:
            risks.append("negative ROE")
    margin = _num(metrics.get("profit_margin"))
    if margin is not None:
        parts.append((_band(margin, [(-0.05, 5), (0.0, 30), (0.05, 55), (0.15, 80), (0.30, 95)]), 0.3))
        if margin < 0:
            risks.append("negative profit margin")
    op_margin = _num(metrics.get("operating_margin"))
    if op_margin is not None:
        parts.append((_band(op_margin, [(-0.05, 5), (0.0, 30), (0.10, 60), (0.25, 85), (0.40, 95)]), 0.2))
    return _weighted(parts)


def _growth(metrics, reasons, risks) -> float | None:
    parts: list[tuple[float, float]] = []
    revenue = _num(metrics.get("revenue_growth"))
    if revenue is not None:
        parts.append((_band(revenue, [(-0.20, 5), (-0.05, 30), (0.0, 50), (0.10, 75), (0.25, 95)]), 0.5))
        if revenue >= 0.10:
            reasons.append("double-digit revenue growth")
        elif revenue < -0.05:
            risks.append("revenue shrinking")
    earnings = _num(metrics.get("earnings_growth"))
    if earnings is not None:
        # Earnings growth is noisy (one-off items, low base), so cap the
        # upside and treat deep declines as a real warning.
        parts.append((_band(earnings, [(-0.50, 0), (-0.10, 30), (0.0, 50), (0.15, 75), (0.40, 90)]), 0.5))
        if earnings < -0.10:
            risks.append("earnings declining")
    return _weighted(parts)


def _financial_health(metrics, reasons, risks) -> float | None:
    parts: list[tuple[float, float]] = []
    de = _num(metrics.get("debt_to_equity"))
    if de is not None:
        # yfinance reports debtToEquity in percent for many tickers
        # (e.g. 150 means 1.5x); the provider normalises to a ratio, but
        # guard here too so hand-written CSVs do not explode the score.
        ratio = de / 100.0 if de > 20 else de
        parts.append((_band(ratio, [(0.3, 95), (0.8, 80), (1.5, 55), (2.5, 30), (4.0, 10)], invert=True), 0.45))
        if ratio > 2.0:
            risks.append("high debt-to-equity")
        elif ratio < 0.5:
            reasons.append("low leverage")
    current = _num(metrics.get("current_ratio"))
    if current is not None:
        parts.append((_band(current, [(0.8, 20), (1.0, 45), (1.5, 75), (2.5, 90)], invert=False), 0.30))
        if current < 1.0:
            risks.append("current ratio below 1")
    fcf = _num(metrics.get("free_cash_flow"))
    if fcf is not None:
        parts.append((85.0 if fcf > 0 else 20.0, 0.25))
        if fcf > 0:
            reasons.append("positive free cash flow")
        else:
            risks.append("negative free cash flow")
    return _weighted(parts)


def _valuation(metrics, reasons, risks) -> float | None:
    parts: list[tuple[float, float]] = []
    pe = _num(metrics.get("pe_ratio"))
    if pe is not None:
        if pe <= 0:
            parts.append((10.0, 0.6))
            risks.append("negative earnings (no P/E)")
        else:
            parts.append((_band(pe, [(10, 90), (15, 80), (25, 60), (40, 35), (70, 15)], invert=True), 0.6))
            if pe <= 15:
                reasons.append("reasonable P/E")
            elif pe > 40:
                risks.append("high P/E valuation")
    pb = _num(metrics.get("pb_ratio"))
    # Guard against unit-mismatched P/B values that may already sit in a
    # cache: P/B should roughly equal P/E x ROE. Skip P/B when it is
    # wildly inconsistent rather than scoring a data error.
    roe = _num(metrics.get("roe"))
    if (
        pb is not None
        and pe is not None
        and roe is not None
        and 3 <= pe <= 60
        and 0.02 <= roe <= 2
        and (pb < pe * roe / 4 or pb > pe * roe * 4)
    ):
        pb = None
    if pb is not None and pb > 0:
        parts.append((_band(pb, [(1.0, 90), (2.0, 75), (4.0, 55), (8.0, 30), (15.0, 15)], invert=True), 0.4))
    return _weighted(parts)


def _shareholder_return(metrics, reasons) -> float | None:
    dy = _num(metrics.get("dividend_yield"))
    if dy is None:
        return None
    # A yield above ~8% often signals a falling price rather than
    # generosity, so the band peaks in the 3-6% range.
    score = _band(dy, [(0.0, 40), (0.01, 55), (0.03, 80), (0.06, 85), (0.10, 55)])
    if 0.03 <= dy <= 0.07:
        reasons.append("healthy dividend yield")
    return score


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _band(value: float, anchors: list[tuple[float, float]], invert: bool = False) -> float:
    """Piecewise-linear score from (value, score) anchors sorted by value."""

    if value <= anchors[0][0]:
        return anchors[0][1] if not invert else anchors[0][1]
    for (x0, y0), (x1, y1) in zip(anchors, anchors[1:]):
        if value <= x1:
            if x1 == x0:
                return y1
            fraction = (value - x0) / (x1 - x0)
            return y0 + fraction * (y1 - y0)
    return anchors[-1][1]


def _weighted(parts: list[tuple[float, float]]) -> float | None:
    if not parts:
        return None
    total = sum(weight for _, weight in parts)
    return sum(score * weight for score, weight in parts) / total


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
