from src.data_providers.fundamentals_provider import FundamentalsProvider, normalize_info
from src.fundamentals import combine_scores, score_fundamentals


STRONG = {
    "pe_ratio": 18,
    "pb_ratio": 3,
    "roe": 0.28,
    "profit_margin": 0.25,
    "operating_margin": 0.30,
    "revenue_growth": 0.18,
    "earnings_growth": 0.22,
    "debt_to_equity": 0.4,
    "current_ratio": 1.8,
    "free_cash_flow": 1_000_000,
    "dividend_yield": 0.02,
}

WEAK = {
    "pe_ratio": 65,
    "pb_ratio": 9,
    "roe": -0.05,
    "profit_margin": -0.02,
    "operating_margin": -0.01,
    "revenue_growth": -0.12,
    "earnings_growth": -0.30,
    "debt_to_equity": 3.0,
    "current_ratio": 0.8,
    "free_cash_flow": -500_000,
    "dividend_yield": 0.0,
}


def test_strong_company_scores_high_with_full_coverage():
    result = score_fundamentals(STRONG, sector="semiconductor")
    assert result.status == "ok"
    assert result.coverage == 1.0
    assert result.score >= 75
    assert "strong ROE" in result.reasons


def test_weak_company_scores_low_and_flags_risks():
    result = score_fundamentals(WEAK, sector="consumer")
    assert result.score <= 35
    assert "earnings declining" in result.risks
    assert "high P/E valuation" in result.risks


def test_etf_is_not_penalised_for_missing_financials():
    result = score_fundamentals({}, sector="ETF")
    assert result.status == "not_applicable"
    assert result.score is None
    combined, basis = combine_scores(82, result, {})
    assert combined == 82
    assert basis == "technical only"


def test_missing_data_renormalises_instead_of_scoring_zero():
    result = score_fundamentals({"roe": 0.30, "profit_margin": 0.30}, sector="technology")
    assert result.score is not None and result.score >= 80
    assert result.coverage < 0.4
    # Thin coverage must not swing the blended score much.
    combined, _ = combine_scores(50, result, {})
    assert 50 < combined < 65


def test_combine_scores_default_is_half_half():
    result = score_fundamentals(STRONG, sector="semiconductor")
    combined, basis = combine_scores(60, result, {})
    expected = round(0.5 * 60 + 0.5 * result.score)
    assert combined == expected
    assert "fundamental" in basis


def test_normalize_info_converts_percent_style_fields():
    row = normalize_info(
        "AAPL",
        {"trailingPE": 30, "debtToEquity": 154.0, "dividendYield": 3.2, "returnOnEquity": 1.4},
    )
    assert row["pe_ratio"] == 30
    assert row["debt_to_equity"] == 1.54
    assert row["dividend_yield"] == 0.032


def test_normalize_info_drops_unit_mismatched_pb_and_fixes_low_yield():
    # B-share price over A-share book value: P/B ~0.001 while
    # P/E x ROE implies ~1.7. Dividend yield in percent points.
    row = normalize_info(
        "BRK-B",
        {
            "trailingPE": 16.2,
            "priceToBook": 0.00109,
            "returnOnEquity": 0.1057,
            "dividendYield": 0.33,
        },
    )
    assert row["pb_ratio"] is None
    assert row["dividend_yield"] == 0.0033

    # USD ADR price over TWD book value: P/B ~67 vs implied ~9.8.
    row = normalize_info(
        "TSM",
        {"trailingPE": 23.4, "priceToBook": 67.2, "returnOnEquity": 0.4186},
    )
    assert row["pb_ratio"] is None

    # A genuinely high P/B consistent with P/E x ROE is kept, and a
    # high-but-plausible fractional yield is not rescaled.
    row = normalize_info(
        "AAPL",
        {
            "trailingPE": 38.2,
            "priceToBook": 44.4,
            "returnOnEquity": 1.42,
            "dividendYield": 0.12,
        },
    )
    assert row["pb_ratio"] == 44.4
    assert row["dividend_yield"] == 0.12


def test_scoring_skips_unit_mismatched_pb_from_stale_cache():
    metrics = dict(STRONG, pe_ratio=16.2, pb_ratio=0.00109, roe=0.1057)
    result = score_fundamentals(metrics)
    without_pb = score_fundamentals(dict(metrics, pb_ratio=None))
    assert result.subscores["valuation"] == without_pb.subscores["valuation"]


def test_provider_caches_and_keeps_stale_row_on_failure(tmp_path):
    cache = tmp_path / "fundamentals.csv"
    calls = {"count": 0}

    def fetch(ticker):
        calls["count"] += 1
        if calls["count"] > 1:
            raise RuntimeError("rate limited")
        return {"trailingPE": 20, "returnOnEquity": 0.2}

    provider = FundamentalsProvider(cache_path=cache, cache_days=1, fetch_info=fetch)
    frame, results = provider.update_tickers(["2330.TW"])
    assert results[0].status == "ok"
    assert frame.iloc[0]["pe_ratio"] == 20

    # Fresh cache: no second fetch.
    _, results = provider.update_tickers(["2330.TW"])
    assert results[0].status == "cached"
    assert calls["count"] == 1

    # Forced refresh fails: stale row is kept, not dropped.
    frame, results = provider.update_tickers(["2330.TW"], force=True)
    assert results[0].status == "stale"
    assert frame.iloc[0]["pe_ratio"] == 20
