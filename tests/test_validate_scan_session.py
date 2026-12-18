import os

from validate_scan_session import manual_backfill_allowed


def set_env(monkeypatch, *, event, workflow, workflow_ref=''):
    monkeypatch.setenv('GITHUB_EVENT_NAME', event)
    monkeypatch.setenv('GITHUB_WORKFLOW', workflow)
    monkeypatch.setenv('GITHUB_WORKFLOW_REF', workflow_ref)


def test_full_validation_pull_request_may_replay_prior_completed_session(monkeypatch):
    set_env(monkeypatch, event='pull_request', workflow='StockScout Full Validation')
    assert manual_backfill_allowed() is True


def test_full_validation_main_push_and_manual_dispatch_are_allowed(monkeypatch):
    set_env(monkeypatch, event='push', workflow='StockScout Full Validation')
    assert manual_backfill_allowed() is True
    set_env(monkeypatch, event='workflow_dispatch', workflow='StockScout Full Validation')
    assert manual_backfill_allowed() is True


def test_direct_daily_scan_dispatch_never_gets_full_validation_exception(monkeypatch):
    set_env(monkeypatch, event='workflow_dispatch', workflow='Daily Stock Screening (Post-Market)')
    assert manual_backfill_allowed() is False


def test_scheduled_nightly_never_gets_full_validation_exception(monkeypatch):
    set_env(monkeypatch, event='schedule', workflow='Daily Stock Screening (Post-Market)')
    assert manual_backfill_allowed() is False


def test_unrelated_pull_request_cannot_claim_backfill(monkeypatch):
    set_env(monkeypatch, event='pull_request', workflow='StockScout Validation')
    assert manual_backfill_allowed() is False


def test_workflow_ref_can_identify_full_validation_caller(monkeypatch):
    set_env(
        monkeypatch,
        event='pull_request',
        workflow='Reusable called workflow',
        workflow_ref='Garrincha077/StockScreener-next/.github/workflows/stockscout_full_validation.yml@refs/pull/18/merge',
    )
    assert manual_backfill_allowed() is True

def test_delayed_schedule_after_midnight_uses_previous_market_session():
    from datetime import datetime
    from validate_scan_session import expected_session
    assert str(expected_session(datetime.fromisoformat("2026-12-10T04:55:00-05:00"))) == "2026-12-09"
    assert str(expected_session(datetime.fromisoformat("2026-12-10T16:30:00-05:00"))) == "2026-12-10"


def test_holiday_weekend_and_early_close_preserve_publication_floor():
    from datetime import datetime
    from validate_scan_session import expected_session
    assert str(expected_session(datetime.fromisoformat("2026-11-27T13:15:00-05:00"))) == "2026-11-25"
    assert str(expected_session(datetime.fromisoformat("2026-11-27T16:30:00-05:00"))) == "2026-11-27"
    assert str(expected_session(datetime.fromisoformat("2026-11-28T10:00:00-05:00"))) == "2026-11-27"
    assert str(expected_session(datetime.fromisoformat("2026-12-25T18:00:00-05:00"))) == "2026-12-24"


def test_exact_session_fails_closed_for_stale_and_future_bars():
    import pandas as pd
    import pytest
    from datetime import date
    from validate_scan_session import validate_prices

    def bar(day):
        return pd.DataFrame({"Close": [1]}, index=pd.DatetimeIndex([day]))

    expected = date(2026, 12, 9)
    assert validate_prices({"SPY": bar("2026-12-09"), "AAA": bar("2026-12-09")}, expected) == (1, 1)
    with pytest.raises(SystemExit, match="SPY session"):
        validate_prices({"SPY": bar("2026-12-08"), "AAA": bar("2026-12-08")}, expected)
    with pytest.raises(SystemExit, match="later session"):
        validate_prices({"SPY": bar("2026-12-09"), "AAA": bar("2026-12-10")}, expected)
