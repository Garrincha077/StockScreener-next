from src.data.fundamentals_fetcher import analyze_fundamentals_for_signal
from src.screening.fast_batch_processor import FastOptimizedBatchProcessor


def test_null_optional_fundamentals_do_not_break_fast_scan():
    raw = {
        "ticker": "AMZN",
        "revenue_yoy_change": None,
        "revenue_qoq_change": None,
        "eps_yoy_change": None,
        "eps_qoq_change": None,
        "inventory_qoq_change": None,
        "margin_change": None,
        "quarterly_revenue": {"2026-Q1": 100.0, "2026-Q2": 110.0},
    }

    cleaned = FastOptimizedBatchProcessor._sanitize_quarterly_data(raw)

    assert cleaned["ticker"] == "AMZN"
    assert "revenue_yoy_change" not in cleaned
    assert "eps_yoy_change" not in cleaned
    assert "inventory_qoq_change" not in cleaned

    result = analyze_fundamentals_for_signal(cleaned)
    assert result["revenue_trend"] == "flat"
    assert result["eps_trend"] == "flat"
    assert result["inventory_signal"] == "neutral"
    assert result["supports_breakout"] is False


def test_real_numeric_fundamentals_are_preserved():
    raw = {
        "revenue_yoy_change": 18.0,
        "revenue_qoq_change": 4.0,
        "eps_yoy_change": 25.0,
        "inventory_qoq_change": 3.0,
        "margin_change": 1.2,
    }

    cleaned = FastOptimizedBatchProcessor._sanitize_quarterly_data(raw)

    assert cleaned == raw
    result = analyze_fundamentals_for_signal(cleaned)
    assert result["revenue_trend"] == "accelerating"
    assert result["eps_trend"] == "accelerating"
    assert result["inventory_signal"] == "neutral"
    assert result["supports_breakout"] is True


def test_batched_provider_intraday_bar_is_excluded_before_scoring(monkeypatch):
    from datetime import date

    import pandas as pd
    from src.screening import fast_batch_processor as module

    processor = FastOptimizedBatchProcessor.__new__(FastOptimizedBatchProcessor)
    processor.price_cutoff = date(2026, 12, 9)
    processor.price_history = {}
    raw = pd.DataFrame(
        {"Close": [100.0] * 200 + [999.0]},
        index=pd.date_range(end="2026-12-10", periods=201, freq="D"),
    )
    monkeypatch.setattr(module.yf, "download", lambda *a, **kw: raw)
    processor.price_history = processor._download_chunk(["SPY"])
    assert processor.fetch_spy_data() is True
    assert processor.spy_price == 100.0
    assert processor.spy_data.index[-1].date() == processor.price_cutoff

    processor.price_history = {}
    monkeypatch.setattr(
        module.OptimizedBatchProcessor, "fetch_spy_data",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Unbounded SPY fallback")),
    )
    monkeypatch.setattr(
        module.OptimizedBatchProcessor, "analyze_single_stock",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Unbounded ticker fallback")),
    )
    assert processor.fetch_spy_data() is False
    assert processor.analyze_single_stock("XYZ", 1., 1000., 0) is None
