"""Fundamental metrics provider (yfinance) with CSV caching.

Financial statements change quarterly, but valuation ratios move with the
daily price, so the cache defaults to one day.  If a refresh fails (rate
limit, network), the stale cached row is kept instead of dropping the
ticker from the report.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

import pandas as pd

try:
    import yfinance as _yf
except ImportError:  # pragma: no cover
    yf: Any | None = None
else:
    yf = _yf


METRIC_COLUMNS = [
    "ticker",
    "quote_type",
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
    "market_cap",
    "fetched_at",
    "status",
]

# yfinance ``Ticker.info`` key -> normalised column name.
_INFO_KEYS = {
    "quoteType": "quote_type",
    "trailingPE": "pe_ratio",
    "priceToBook": "pb_ratio",
    "returnOnEquity": "roe",
    "profitMargins": "profit_margin",
    "operatingMargins": "operating_margin",
    "revenueGrowth": "revenue_growth",
    "earningsGrowth": "earnings_growth",
    "debtToEquity": "debt_to_equity",
    "currentRatio": "current_ratio",
    "freeCashflow": "free_cash_flow",
    "dividendYield": "dividend_yield",
    "marketCap": "market_cap",
}


@dataclass(frozen=True)
class FundamentalsResult:
    ticker: str
    status: str  # ok | cached | stale | error
    message: str = ""


def normalize_info(ticker: str, info: dict[str, Any]) -> dict[str, Any]:
    """Map a raw yfinance info dict to the normalised metric columns."""

    row: dict[str, Any] = {"ticker": ticker}
    for source_key, column in _INFO_KEYS.items():
        row[column] = info.get(source_key)

    # debtToEquity is reported in percent (154.0 == 1.54x) for most
    # tickers; convert anything implausibly large for a ratio.
    de = row.get("debt_to_equity")
    if isinstance(de, (int, float)) and de > 10:
        row["debt_to_equity"] = de / 100.0

    # dividendYield is normally a fraction (0.032 == 3.2%), but some
    # tickers report percent points instead (0.33 == 0.33%). A fraction
    # above 0.15 would be a >15% yield, so treat anything larger as
    # percent points; this also catches low yielders the old >0.5
    # threshold missed.
    dy = row.get("dividend_yield")
    if isinstance(dy, (int, float)) and dy > 0.15:
        row["dividend_yield"] = dy / 100.0

    # priceToBook can mix share classes or currencies (e.g. a B-share
    # price over A-share book value, or a USD ADR price over TWD book
    # value), producing values orders of magnitude off. Cross-check with
    # the identity P/B ~= P/E x ROE and drop P/B when it is wildly
    # inconsistent; valuation then rests on P/E alone instead of a
    # fabricated-looking bargain or bubble. The P/E and ROE ranges keep
    # the identity meaningful (near-zero earnings break it).
    pe = row.get("pe_ratio")
    pb = row.get("pb_ratio")
    roe = row.get("roe")
    if (
        isinstance(pe, (int, float))
        and isinstance(pb, (int, float))
        and isinstance(roe, (int, float))
        and 3 <= pe <= 60
        and 0.02 <= roe <= 2
        and pb > 0
    ):
        implied_pb = pe * roe
        if pb < implied_pb / 4 or pb > implied_pb * 4:
            row["pb_ratio"] = None

    row["fetched_at"] = datetime.now().isoformat(timespec="seconds")
    row["status"] = "ok"
    return row


class FundamentalsProvider:
    def __init__(
        self,
        cache_path: str | Path,
        cache_days: int = 1,
        fetch_info: Callable[[str], dict[str, Any]] | None = None,
    ):
        self.cache_path = Path(cache_path)
        self.cache_days = max(0, int(cache_days))
        self._fetch_info = fetch_info or self._fetch_info_yfinance

    def load_cache(self) -> pd.DataFrame:
        if not self.cache_path.exists():
            return pd.DataFrame(columns=METRIC_COLUMNS)
        data = pd.read_csv(self.cache_path)
        for column in METRIC_COLUMNS:
            if column not in data.columns:
                data[column] = pd.NA
        return data[METRIC_COLUMNS]

    def update_tickers(
        self, tickers: Iterable[str], force: bool = False
    ) -> tuple[pd.DataFrame, list[FundamentalsResult]]:
        cache = self.load_cache()
        cached = {
            str(row["ticker"]).strip(): row
            for row in cache.to_dict("records")
            if str(row.get("ticker", "")).strip()
        }
        rows: dict[str, dict[str, Any]] = dict(cached)
        results: list[FundamentalsResult] = []

        for ticker in sorted({str(t).strip() for t in tickers if str(t).strip()}):
            existing = cached.get(ticker)
            if existing is not None and not force and self._is_fresh(existing):
                results.append(FundamentalsResult(ticker, "cached"))
                continue
            try:
                info = self._fetch_info(ticker)
                if not info:
                    raise ValueError("empty info response")
                rows[ticker] = normalize_info(ticker, info)
                results.append(FundamentalsResult(ticker, "ok"))
            except Exception as exc:  # noqa: BLE001 - report per ticker
                if existing is not None:
                    stale = dict(existing)
                    stale["status"] = "stale"
                    rows[ticker] = stale
                    results.append(FundamentalsResult(ticker, "stale", str(exc)))
                else:
                    rows[ticker] = {
                        "ticker": ticker,
                        "fetched_at": datetime.now().isoformat(timespec="seconds"),
                        "status": "error",
                    }
                    results.append(FundamentalsResult(ticker, "error", str(exc)))

        frame = pd.DataFrame(list(rows.values()), columns=METRIC_COLUMNS)
        frame = frame.sort_values("ticker", ignore_index=True)
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(self.cache_path, index=False)
        return frame, results

    def _is_fresh(self, row: dict[str, Any]) -> bool:
        if str(row.get("status", "")) == "error":
            return False
        fetched = pd.to_datetime(row.get("fetched_at"), errors="coerce")
        if pd.isna(fetched):
            return False
        return fetched.date() >= date.today() - timedelta(days=self.cache_days)

    @staticmethod
    def _fetch_info_yfinance(ticker: str) -> dict[str, Any]:
        if yf is None:
            raise RuntimeError("yfinance is not installed. Run: pip install -r requirements.txt")
        return dict(yf.Ticker(ticker).info or {})
