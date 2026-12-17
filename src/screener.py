"""Rule-based stock screener for Phase 2."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from src.fundamentals import FUNDAMENTAL_COLUMNS, combine_scores, score_fundamentals
from src.indicators import add_indicators
from src.universe_provider import UNIVERSE_COLUMNS, normalize_universe


RESULT_COLUMNS = [
    "ticker",
    "market",
    "name",
    "sector",
    "close",
    "ma20",
    "ma60",
    "ma120",
    "rsi14",
    "macd",
    "macd_signal",
    "volume_ratio",
    "return_20d",
    "return_60d",
    "volatility",
    "max_drawdown",
    "technical_score",
    *FUNDAMENTAL_COLUMNS,
    "score",
    "score_basis",
    "signal",
    "reason",
]


@dataclass(frozen=True)
class ScreenerPaths:
    config_dir: Path
    price_dir: Path
    output_path: Path
    universe_dir: Path | None = None
    fundamentals_path: Path | None = None


def load_universe(config_dir: str | Path) -> pd.DataFrame:
    """Read TW and US universe files and return one normalized table."""

    return load_universe_from_sources(config_dir=config_dir, universe_dir=None)


def load_universe_from_sources(config_dir: str | Path, universe_dir: str | Path | None = None) -> pd.DataFrame:
    """Read generated universe cache first, falling back to config universe files."""

    config_path = Path(config_dir)
    generated_path = Path(universe_dir) if universe_dir is not None else None
    frames = []
    for generated_name, config_name in (
        ("universe_tw.csv", "universe_tw.csv"),
        ("universe_us.csv", "universe_us.csv"),
    ):
        source_path = None
        if generated_path is not None and (generated_path / generated_name).exists():
            source_path = generated_path / generated_name
        elif (config_path / config_name).exists():
            source_path = config_path / config_name

        if source_path is None:
            continue

        data = pd.read_csv(source_path)
        if "ticker" not in data.columns:
            raise ValueError(f"{source_path} must contain a ticker column")
        frames.append(data.reindex(columns=UNIVERSE_COLUMNS))

    if not frames:
        return pd.DataFrame(columns=UNIVERSE_COLUMNS)
    return normalize_universe(pd.concat(frames, ignore_index=True))


def screen_universe(
    settings: dict[str, Any],
    paths: ScreenerPaths,
) -> pd.DataFrame:
    """Screen all configured tickers and write the result CSV."""

    universe = load_universe_from_sources(paths.config_dir, paths.universe_dir)
    fundamentals = load_fundamentals(paths.fundamentals_path)
    rows = [
        screen_ticker(
            record,
            settings,
            paths.price_dir,
            fundamental_row=fundamentals.get(str(record.get("ticker", "")).strip()),
        )
        for record in _dataframe_records(universe)
    ]
    result = pd.DataFrame(rows, columns=RESULT_COLUMNS)
    result = result.sort_values(["score", "ticker"], ascending=[False, True], ignore_index=True)

    paths.output_path.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(paths.output_path, index=False)
    return result


def load_fundamentals(path: str | Path | None) -> dict[str, dict[str, Any]]:
    """Read data/fundamentals.csv (if present) keyed by ticker."""

    if path is None or not Path(path).exists():
        return {}
    data = pd.read_csv(path)
    if "ticker" not in data.columns:
        return {}
    return {
        str(row["ticker"]).strip(): row
        for row in data.to_dict("records")
        if str(row.get("ticker", "")).strip()
    }


def screen_ticker(
    universe_row: dict[str, Any],
    settings: dict[str, Any],
    price_dir: str | Path,
    fundamental_row: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ticker = str(universe_row["ticker"]).strip()
    price_path = _price_path(Path(price_dir), ticker)
    base = {
        "ticker": ticker,
        "market": universe_row.get("market", ""),
        "name": universe_row.get("name", ""),
        "sector": universe_row.get("sector", ""),
    }

    if not price_path.exists():
        return _error_row(base, f"missing price file: {price_path.name}")

    prices = pd.read_csv(price_path, parse_dates=["Date"])
    if prices.empty:
        return _error_row(base, "empty price file")

    indicators = add_indicators(prices).dropna(subset=["Close"])
    if indicators.empty:
        return _error_row(base, "no usable price rows")

    latest = indicators.iloc[-1]
    technical_score, _tech_signal, tech_reason = score_latest(latest, settings)

    fundamental = None
    fundamental_fields: dict[str, Any] = {column: pd.NA for column in FUNDAMENTAL_COLUMNS}
    if fundamental_row is not None:
        fundamental = score_fundamentals(fundamental_row, sector=str(base["sector"]))
        fundamental_fields = {
            "fundamental_score": fundamental.score if fundamental.score is not None else pd.NA,
            "fundamental_coverage": fundamental.coverage,
            "profitability_score": fundamental.subscores.get("profitability"),
            "growth_score": fundamental.subscores.get("growth"),
            "financial_health_score": fundamental.subscores.get("financial_health"),
            "valuation_score": fundamental.subscores.get("valuation"),
            "pe_ratio": _number(fundamental_row.get("pe_ratio")),
            "pb_ratio": _number(fundamental_row.get("pb_ratio")),
            "roe": _number(fundamental_row.get("roe")),
            "profit_margin": _number(fundamental_row.get("profit_margin")),
            "operating_margin": _number(fundamental_row.get("operating_margin")),
            "revenue_growth": _number(fundamental_row.get("revenue_growth")),
            "earnings_growth": _number(fundamental_row.get("earnings_growth")),
            "debt_to_equity": _number(fundamental_row.get("debt_to_equity")),
            "current_ratio": _number(fundamental_row.get("current_ratio")),
            "free_cash_flow": _number(fundamental_row.get("free_cash_flow")),
            "dividend_yield": _number(fundamental_row.get("dividend_yield")),
            "fundamental_reason": "; ".join(fundamental.reasons),
            "fundamental_risk": "; ".join(fundamental.risks),
        }

    score, score_basis = combine_scores(technical_score, fundamental, settings)
    rsi_value = _to_float(latest.get("RSI14"))
    signal, guardrail_reason = _combined_signal(score, technical_score, fundamental, rsi_value)
    reason = tech_reason
    if fundamental is not None and fundamental.reasons:
        reason = "; ".join([tech_reason, *fundamental.reasons])
    if guardrail_reason:
        reason = "; ".join([reason, guardrail_reason])

    return {
        **base,
        "close": _number(latest.get("Close")),
        "ma20": _number(latest.get("MA20")),
        "ma60": _number(latest.get("MA60")),
        "ma120": _number(latest.get("MA120")),
        "rsi14": _number(latest.get("RSI14")),
        "macd": _number(latest.get("MACD")),
        "macd_signal": _number(latest.get("MACD_signal")),
        "volume_ratio": _number(latest.get("Volume_Ratio")),
        "return_20d": _number(latest.get("Return_20D")),
        "return_60d": _number(latest.get("Return_60D")),
        "volatility": _number(latest.get("Volatility_20D")),
        "max_drawdown": _number(latest.get("Max_Drawdown")),
        "technical_score": technical_score,
        **fundamental_fields,
        "score": score,
        "score_basis": score_basis,
        "signal": signal,
        "reason": reason,
    }


def score_latest(latest: pd.Series, settings: dict[str, Any]) -> tuple[int, str, str]:
    screener = settings.get("screener", {}) if isinstance(settings, dict) else {}
    min_volume_ratio = float(screener.get("min_volume_ratio", 1.0))

    score = 0
    reasons: list[str] = []
    close = latest.get("Close")

    if _gt(close, latest.get("MA20")):
        score += 10
        _add_reason(reasons, "close above MA20")
    if _gt(close, latest.get("MA60")):
        score += 10
        _add_reason(reasons, "close above MA60")
    if _gt(close, latest.get("MA120")):
        score += 10
        _add_reason(reasons, "close above MA120")

    if _gt(latest.get("Return_20D"), 0):
        score += 8
        _add_reason(reasons, "positive 20d return")
    if _gt(latest.get("Return_60D"), 0):
        score += 8
        _add_reason(reasons, "positive 60d return")
    if _gt(latest.get("MACD"), latest.get("MACD_signal")):
        score += 4
        _add_reason(reasons, "MACD above signal")

    if _gte(latest.get("Volume_Ratio"), min_volume_ratio):
        score += 10
        _add_reason(reasons, "volume ratio meets threshold")

    rsi = _to_float(latest.get("RSI14"))
    if rsi is not None:
        if 45 <= rsi <= 70:
            score += 15
            _add_reason(reasons, "RSI in healthy range")
        elif 70 < rsi <= 75:
            score += 5
            _add_reason(reasons, "RSI slightly overbought")
        elif rsi > 75:
            score -= 10
            _add_reason(reasons, "RSI overbought")
        elif rsi < 35:
            score -= 5
            _add_reason(reasons, "RSI weak or oversold")

    volatility = _to_float(latest.get("Volatility_20D"))
    if volatility is not None:
        if volatility <= 0.25:
            score += 10
            _add_reason(reasons, "low volatility")
        elif volatility <= 0.45:
            score += 5
            _add_reason(reasons, "moderate volatility")
        else:
            score -= 5
            _add_reason(reasons, "high volatility")

    max_drawdown_value = _to_float(latest.get("Max_Drawdown"))
    if max_drawdown_value is not None:
        if max_drawdown_value >= -0.10:
            score += 10
            _add_reason(reasons, "limited drawdown")
        elif max_drawdown_value >= -0.20:
            score += 5
            _add_reason(reasons, "moderate drawdown")
        else:
            score -= 5
            _add_reason(reasons, "large drawdown risk")

    if _gte(close, latest.get("MA60")):
        score += 5
    elif _gt(latest.get("MA60"), close):
        score -= 10
        _add_reason(reasons, "below MA60")

    score = _clamp_score(score)

    if score >= 80 and rsi is not None and rsi <= 70:
        signal = "BUY"
    elif score >= 70 and rsi is not None and rsi <= 75:
        signal = "WATCH"
    elif score >= 60:
        signal = "WATCH"
    elif score >= 40:
        signal = "NEUTRAL"
    else:
        signal = "AVOID"

    if rsi is not None and rsi > 75:
        if signal == "BUY":
            signal = "WATCH"
        _add_reason(reasons, "trend is strong but RSI is overbought; avoid chasing high")

    return score, signal, "; ".join(reasons) if reasons else "no rules passed"


def _combined_signal(score, technical_score, fundamental, rsi):
    """Signal from the blended score, with long-term guardrails.

    A strong chart cannot make a fundamentally weak company a BUY, and a
    great company with a broken chart is a WATCH (wait for entry), not a
    chase.  Overbought RSI still caps the signal at WATCH.
    """

    fund_score = fundamental.score if fundamental is not None else None
    fund_trusted = (
        fund_score is not None
        and fundamental is not None
        and fundamental.coverage >= 0.4
    )
    if score >= 80 and (rsi is None or rsi <= 70):
        signal = "BUY"
    elif score >= 60:
        signal = "WATCH"
    elif score >= 40:
        signal = "NEUTRAL"
    else:
        signal = "AVOID"

    guardrail = ""
    if signal == "BUY" and fund_trusted and fund_score is not None and fund_score < 50:
        signal = "WATCH"
        guardrail = "strong chart but weak fundamentals; not a long-term buy yet"
    if signal == "BUY" and technical_score < 50:
        signal = "WATCH"
        guardrail = "strong fundamentals but weak trend; wait for a better entry"
    if rsi is not None and rsi > 75 and signal == "BUY":
        signal = "WATCH"
        guardrail = "trend is strong but RSI is overbought; avoid chasing high"
    return signal, guardrail


def _price_path(price_dir: Path, ticker: str) -> Path:
    safe_ticker = ticker.replace("/", "_").replace("\\", "_")
    return price_dir / f"{safe_ticker}.csv"


def _error_row(base: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        **base,
        "close": pd.NA,
        "ma20": pd.NA,
        "ma60": pd.NA,
        "ma120": pd.NA,
        "rsi14": pd.NA,
        "macd": pd.NA,
        "macd_signal": pd.NA,
        "volume_ratio": pd.NA,
        "return_20d": pd.NA,
        "return_60d": pd.NA,
        "volatility": pd.NA,
        "max_drawdown": pd.NA,
        "technical_score": 0,
        **{column: pd.NA for column in FUNDAMENTAL_COLUMNS},
        "score": 0,
        "score_basis": "",
        "signal": "ERROR",
        "reason": reason,
    }


def _number(value: Any) -> float | None:
    if pd.isna(value):
        return None
    return float(value)


def _to_float(value: Any) -> float | None:
    if pd.isna(value):
        return None
    return float(value)


def _clamp_score(score: int) -> int:
    return max(0, min(100, int(score)))


def _add_reason(reasons: list[str], reason: str) -> None:
    if reason not in reasons:
        reasons.append(reason)


def _gt(left: Any, right: Any) -> bool:
    return not pd.isna(left) and not pd.isna(right) and float(left) > float(right)


def _gte(left: Any, right: Any) -> bool:
    return not pd.isna(left) and not pd.isna(right) and float(left) >= float(right)


def _dataframe_records(data: pd.DataFrame) -> list[dict[str, Any]]:
    return [{str(key): value for key, value in record.items()} for record in data.to_dict("records")]


def _between(value: Any, lower: float, upper: float) -> bool:
    return not pd.isna(value) and lower <= float(value) <= upper
