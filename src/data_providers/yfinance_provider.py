"""yfinance-based OHLCV data provider with local CSV caching."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, cast

import json
import urllib.request

import pandas as pd

try:
    import yfinance as _yf
except ImportError:  # pragma: no cover - exercised only when dependency is missing
    yf: Any | None = None
else:
    yf = _yf


PRICE_COLUMNS = ["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]


@dataclass(frozen=True)
class DownloadResult:
    ticker: str
    status: str
    rows: int
    latest_date: str | None
    latest_close: float | None
    cache_path: Path
    message: str = ""

def merge_price_frames(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    """Merge a fresh download with the existing cache, keyed by Date.

    Rows only in the cache (e.g. previously backfilled trading days that
    yfinance later drops again) are preserved; when both have a date the
    fresh download wins. The result is trimmed to the download window so
    the cache does not grow without bound.
    """
    if old is None or old.empty:
        return new.sort_values("Date").reset_index(drop=True)
    combined = pd.concat([old, new], ignore_index=True)
    combined["Date"] = pd.to_datetime(combined["Date"]).dt.tz_localize(None)
    combined = combined.drop_duplicates(subset=["Date"], keep="last")
    combined = combined[combined["Date"] >= new["Date"].min()]
    return combined.sort_values("Date").reset_index(drop=True)


def find_missing_dates(
    frame: pd.DataFrame, reference_dates: Iterable[pd.Timestamp], limit: int = 15
) -> list[pd.Timestamp]:
    """Reference trading days inside the frame's span that the frame lacks.

    Only the most recent ``limit`` gaps are returned so a long suspension
    does not trigger a flood of backfill requests.
    """
    if frame.empty:
        return []
    have = set(pd.to_datetime(frame["Date"]).dt.normalize())
    start = min(have)
    missing = sorted(
        {pd.Timestamp(d).normalize() for d in reference_dates if pd.Timestamp(d).normalize() >= start}
        - have
    )
    return missing[-limit:]


def parse_twse_stock_day(payload: dict) -> pd.DataFrame:
    """Parse a TWSE STOCK_DAY JSON payload into PRICE_COLUMNS rows."""
    rows = []
    for item in payload.get("data", []):
        try:
            roc_year, month, day = (int(part) for part in str(item[0]).split("/"))
            rows.append(
                {
                    "Date": pd.Timestamp(year=roc_year + 1911, month=month, day=day),
                    "Open": float(str(item[3]).replace(",", "")),
                    "High": float(str(item[4]).replace(",", "")),
                    "Low": float(str(item[5]).replace(",", "")),
                    "Close": float(str(item[6]).replace(",", "")),
                    "Adj Close": float(str(item[6]).replace(",", "")),
                    "Volume": float(str(item[1]).replace(",", "")),
                }
            )
        except (ValueError, IndexError):
            continue
    return pd.DataFrame(rows, columns=PRICE_COLUMNS)


class YFinanceProvider:
    """Download daily OHLCV data and cache it under ``data/prices``."""

    def __init__(self, cache_dir: str | Path):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def cache_path(self, ticker: str) -> Path:
        safe_ticker = ticker.replace("/", "_").replace("\\", "_")
        return self.cache_dir / f"{safe_ticker}.csv"

    def fetch_ohlcv(
        self,
        ticker: str,
        period: str = "1y",
        interval: str = "1d",
        force: bool = False,
    ) -> pd.DataFrame:
        """Return OHLCV data for one ticker, using today's cache when available."""

        ticker = ticker.strip()
        if not ticker:
            raise ValueError("ticker must not be empty")

        # The on-disk cache is daily bars keyed only by ticker. A non-daily
        # request must neither read it (wrong bar size) nor merge into /
        # overwrite it (mixing bar sizes corrupts every downstream
        # indicator), so non-daily downloads bypass the cache entirely.
        if interval != "1d":
            return self._download(ticker=ticker, period=period, interval=interval)

        cache_path = self.cache_path(ticker)
        if cache_path.exists() and not force and self._cache_is_fresh(cache_path):
            return self._read_cache(cache_path)

        data = self._download(ticker=ticker, period=period, interval=interval)
        if cache_path.exists():
            try:
                data = merge_price_frames(self._read_cache(cache_path), data)
            except Exception:  # noqa: BLE001 - a corrupt cache must not block fresh data
                pass
        self._write_cache(data, cache_path)
        return data

    def update_tickers(
        self,
        tickers: Iterable[str],
        period: str = "1y",
        interval: str = "1d",
        force: bool = False,
    ) -> list[DownloadResult]:
        """Download or refresh all tickers and return per-ticker statuses."""

        results: list[DownloadResult] = []
        frames: dict[str, pd.DataFrame] = {}
        for ticker in sorted({item.strip() for item in tickers if str(item).strip()}):
            cache_path = self.cache_path(ticker)
            try:
                data = self.fetch_ohlcv(
                    ticker=ticker,
                    period=period,
                    interval=interval,
                    force=force,
                )
                frames[ticker] = data
                latest = data.iloc[-1] if not data.empty else None
                results.append(
                    DownloadResult(
                        ticker=ticker,
                        status="ok",
                        rows=len(data),
                        latest_date=str(latest["Date"].date()) if latest is not None else None,
                        latest_close=float(latest["Close"]) if latest is not None else None,
                        cache_path=cache_path,
                    )
                )
            except Exception as exc:  # noqa: BLE001 - CLI should report every ticker failure
                # Keep the stale cache in play so gap detection/backfill
                # can still repair it even when yfinance is flaky.
                if cache_path.exists():
                    try:
                        frames[ticker] = self._read_cache(cache_path)
                    except Exception:  # noqa: BLE001
                        pass
                results.append(
                    DownloadResult(
                        ticker=ticker,
                        status="error",
                        rows=0,
                        latest_date=None,
                        latest_close=None,
                        cache_path=cache_path,
                        message=str(exc),
                    )
                )
        # TWSE backfill rows are daily bars; only daily frames may be
        # gap-filled and written back to the daily cache.
        if interval == "1d":
            self._backfill_tw_gaps(frames, results)
        return results

    def _backfill_tw_gaps(
        self, frames: dict[str, pd.DataFrame], results: list[DownloadResult]
    ) -> None:
        """Fill missing TW trading days from the TWSE public API.

        yfinance occasionally drops a whole day for TW ETFs while stocks
        and the index have it; the hole distorts indicators. Reference
        trading days are those present in at least half of the TW frames.
        Unfilled gaps are reported in the result message, never invented.
        """
        tw = {t: f for t, f in frames.items() if t.endswith(".TW") and not f.empty}
        if len(tw) < 2:
            return
        counts: dict[pd.Timestamp, int] = {}
        for frame in tw.values():
            for d in set(pd.to_datetime(frame["Date"]).dt.normalize()):
                counts[d] = counts.get(d, 0) + 1
        reference = [d for d, c in counts.items() if c >= max(2, len(tw) // 2)]
        by_ticker = {r.ticker: i for i, r in enumerate(results)}
        for ticker, frame in tw.items():
            missing = find_missing_dates(frame, reference)
            if not missing:
                continue
            filled_rows, unfilled = self._fetch_twse_rows(ticker, missing)
            note_parts = []
            if not filled_rows.empty:
                merged = pd.concat([frame, filled_rows], ignore_index=True)
                merged["Date"] = pd.to_datetime(merged["Date"]).dt.tz_localize(None)
                merged = (
                    merged.drop_duplicates(subset=["Date"], keep="last")
                    .sort_values("Date")
                    .reset_index(drop=True)
                )
                self._write_cache(merged, self.cache_path(ticker))
                frames[ticker] = merged
                got = sorted(set(pd.to_datetime(filled_rows["Date"]).dt.date))
                note_parts.append(f"backfilled {', '.join(str(d) for d in got)} from TWSE")
                idx = by_ticker.get(ticker)
                if idx is not None:
                    r = results[idx]
                    latest = merged.iloc[-1]
                    results[idx] = DownloadResult(
                        ticker=r.ticker, status=r.status, rows=len(merged),
                        latest_date=str(latest["Date"].date()),
                        latest_close=float(latest["Close"]),
                        cache_path=r.cache_path, message=r.message,
                    )
            if unfilled:
                note_parts.append(
                    "unfilled gaps: " + ", ".join(str(d.date()) for d in unfilled)
                )
            idx = by_ticker.get(ticker)
            if idx is not None and note_parts:
                r = results[idx]
                results[idx] = DownloadResult(
                    ticker=r.ticker, status=r.status, rows=r.rows,
                    latest_date=r.latest_date, latest_close=r.latest_close,
                    cache_path=r.cache_path,
                    message="; ".join(filter(None, [r.message, *note_parts])),
                )

    def _fetch_twse_rows(
        self, ticker: str, missing: list[pd.Timestamp]
    ) -> tuple[pd.DataFrame, list[pd.Timestamp]]:
        stock_no = ticker.removesuffix(".TW")
        wanted = {d.normalize() for d in missing}
        collected: list[pd.DataFrame] = []
        for month_start in sorted({d.replace(day=1) for d in wanted}):
            url = (
                "https://www.twse.com.tw/exchangeReport/STOCK_DAY"
                f"?response=json&date={month_start:%Y%m%d}&stockNo={stock_no}"
            )
            try:
                request = urllib.request.Request(
                    url, headers={"User-Agent": "Mozilla/5.0"}
                )
                with urllib.request.urlopen(request, timeout=20) as response:
                    payload = json.load(response)
                rows = parse_twse_stock_day(payload)
            except Exception:  # noqa: BLE001 - reported as unfilled below
                continue
            if not rows.empty:
                collected.append(
                    rows[pd.to_datetime(rows["Date"]).dt.normalize().isin(wanted)]
                )
        filled = (
            pd.concat(collected, ignore_index=True)
            if collected
            else pd.DataFrame(columns=PRICE_COLUMNS)
        )
        got = set(pd.to_datetime(filled["Date"]).dt.normalize()) if not filled.empty else set()
        return filled, sorted(wanted - got)

    def _download(self, ticker: str, period: str, interval: str) -> pd.DataFrame:
        yf_module = yf
        if yf_module is None:
            raise RuntimeError("yfinance is not installed. Run: pip install -r requirements.txt")

        raw = cast(
            pd.DataFrame | None,
            yf_module.download(
                tickers=ticker,
                period=period,
                interval=interval,
                auto_adjust=False,
                progress=False,
                threads=False,
            ),
        )
        if raw is None or raw.empty:
            raise ValueError(f"No price data returned for {ticker}.")

        data = self._normalize_columns(raw, ticker)
        missing = [column for column in PRICE_COLUMNS if column not in data.columns]
        if "Adj Close" in missing and "Close" in data.columns:
            data["Adj Close"] = data["Close"]
            missing.remove("Adj Close")
        if missing:
            raise ValueError(f"Missing expected columns for {ticker}: {missing}")

        data = data[PRICE_COLUMNS].copy()
        data["Date"] = pd.to_datetime(data["Date"]).dt.tz_localize(None)
        numeric_columns = [column for column in PRICE_COLUMNS if column != "Date"]
        data[numeric_columns] = data[numeric_columns].apply(pd.to_numeric, errors="coerce")
        data = data.dropna(subset=["Date", "Close"]).sort_values("Date")
        if data.empty:
            raise ValueError(f"No usable OHLCV rows returned for {ticker}.")
        return data

    def _normalize_columns(self, raw: pd.DataFrame, ticker: str) -> pd.DataFrame:
        data = raw.copy()
        if isinstance(data.columns, pd.MultiIndex):
            if ticker in data.columns.get_level_values(-1):
                data = data.xs(ticker, axis=1, level=-1)
            else:
                data.columns = data.columns.get_level_values(0)

        data = data.reset_index()
        if "Datetime" in data.columns and "Date" not in data.columns:
            data = data.rename(columns={"Datetime": "Date"})
        return data

    def _read_cache(self, cache_path: Path) -> pd.DataFrame:
        return pd.read_csv(cache_path, parse_dates=["Date"])

    def _write_cache(self, data: pd.DataFrame, cache_path: Path) -> None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        data.to_csv(cache_path, index=False, date_format="%Y-%m-%d")

    def _cache_is_fresh(self, cache_path: Path) -> bool:
        modified = datetime.fromtimestamp(cache_path.stat().st_mtime).date()
        return modified == date.today()
