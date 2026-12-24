import pandas as pd

from src.data_providers.yfinance_provider import (
    YFinanceProvider,
    find_missing_dates,
    merge_price_frames,
    parse_twse_stock_day,
)


def frame(rows):
    return pd.DataFrame(
        [
            {"Date": pd.Timestamp(d), "Open": c, "High": c, "Low": c,
             "Close": c, "Adj Close": c, "Volume": 100}
            for d, c in rows
        ]
    )


def test_merge_preserves_backfilled_row_dropped_by_new_download():
    old = frame([("2026-12-18", 90.0), ("2026-12-21", 93.15), ("2026-12-22", 90.45)])
    new = frame([("2026-12-18", 90.0), ("2026-12-22", 90.45)])
    merged = merge_price_frames(old, new)
    assert [str(d.date()) for d in merged["Date"]] == [
        "2026-12-18", "2026-12-21", "2026-12-22",
    ]
    assert merged.loc[merged["Date"] == "2026-12-21", "Close"].iloc[0] == 93.15


def test_merge_new_download_wins_and_trims_to_window():
    old = frame([("2025-01-02", 50.0), ("2026-12-18", 89.0)])
    new = frame([("2026-12-18", 90.0), ("2026-12-22", 90.45)])
    merged = merge_price_frames(old, new)
    assert [str(d.date()) for d in merged["Date"]] == ["2026-12-18", "2026-12-22"]
    assert merged["Close"].iloc[0] == 90.0


def test_find_missing_dates_uses_reference_days():
    etf = frame([("2026-12-18", 90.0), ("2026-12-22", 90.45)])
    reference = pd.to_datetime(["2026-12-18", "2026-12-21", "2026-12-22"])
    assert find_missing_dates(etf, reference) == [pd.Timestamp("2026-12-21")]


def test_find_missing_dates_ignores_days_before_listing():
    etf = frame([("2026-12-22", 90.45)])
    reference = pd.to_datetime(["2026-12-18", "2026-12-21", "2026-12-22"])
    assert find_missing_dates(etf, reference) == []


def test_parse_twse_stock_day():
    payload = {"data": [[
        "115/12/21", "137,785,525", "12,742,893,901",
        "91.50", "93.25", "91.15", "93.15", "+3.15", "117,876", "",
    ]]}
    rows = parse_twse_stock_day(payload)
    assert str(rows["Date"].iloc[0].date()) == "2026-12-21"
    assert rows["Close"].iloc[0] == 93.15
    assert rows["Volume"].iloc[0] == 137785525


def test_non_daily_fetch_bypasses_daily_cache(tmp_path, monkeypatch):
    provider = YFinanceProvider(cache_dir=tmp_path)
    daily = frame([("2026-12-18", 90.0), ("2026-12-21", 93.15), ("2026-12-22", 90.45)])
    cache_path = provider.cache_path("0050.TW")
    daily.to_csv(cache_path, index=False, date_format="%Y-%m-%d")
    before = cache_path.read_text()

    weekly = frame([("2026-12-14", 88.0), ("2026-12-21", 90.45)])
    monkeypatch.setattr(provider, "_download", lambda **kwargs: weekly)

    # Even with force=True (the Codex review case) and a fresh daily cache,
    # a weekly request returns only weekly bars and leaves the daily
    # cache byte-for-byte untouched.
    for force in (False, True):
        got = provider.fetch_ohlcv("0050.TW", interval="1wk", force=force)
        assert [str(d.date()) for d in got["Date"]] == ["2026-12-14", "2026-12-21"]
        assert cache_path.read_text() == before


def test_non_daily_update_does_not_backfill_into_daily_cache(tmp_path, monkeypatch):
    provider = YFinanceProvider(cache_dir=tmp_path)
    weekly = frame([("2026-12-14", 88.0), ("2026-12-21", 90.45)])
    monkeypatch.setattr(provider, "_download", lambda **kwargs: weekly)
    backfill_calls = []
    monkeypatch.setattr(
        provider, "_backfill_tw_gaps", lambda *args: backfill_calls.append(args)
    )

    results = provider.update_tickers(["0050.TW", "0052.TW"], interval="1wk", force=True)

    assert [r.status for r in results] == ["ok", "ok"]
    assert backfill_calls == []
    assert list(tmp_path.glob("*.csv")) == []
