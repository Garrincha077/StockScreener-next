#!/usr/bin/env python3
"""Fail closed when the nightly price cache is not a completed, coherent US session.

Normal manual publishes require >=16:30 ET. A delayed scheduled run or the
StockScout Full Validation caller can use the exact prior completed session.
No path accepts a stale, future or incomplete canonical session.
"""
from __future__ import annotations

import argparse
import os
import pickle
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

PRICE_CACHE = Path("data/batch_results/price_history_5y.pkl")
MIN_COHERENT_COVERAGE = 0.90
EARLIEST_PUBLISH_MINUTES_ET = 16 * 60 + 30
FULL_VALIDATION_EVENTS = {"push", "pull_request", "workflow_dispatch"}


def last_date(frame: pd.DataFrame | None):
    if frame is None or frame.empty:
        return None
    try:
        idx = pd.DatetimeIndex(frame.index)
        if idx.tz is not None:
            idx = idx.tz_convert("America/New_York").tz_localize(None)
        return idx.max().date()
    except Exception:
        return None


def restrict_prices_to_session(frame: pd.DataFrame, session: date) -> pd.DataFrame:
    """Remove bars after the fixed XNYS session before any signal can use them."""
    idx = pd.DatetimeIndex(frame.index)
    if idx.tz is not None:
        idx = idx.tz_convert("America/New_York")
    return frame.loc[idx.date <= session]


def manual_backfill_allowed() -> bool:
    """Allow prior-session replay only when the caller is Full Validation.

    Reusable workflows inherit the caller's event name. Full Validation may run
    as a PR gate during development, a controlled main push, or an explicit
    workflow_dispatch. A direct Daily Stock Screening dispatch does not match
    the Full Validation workflow identity and therefore remains subject to the
    normal post-close publish guard.
    """
    event = os.getenv("GITHUB_EVENT_NAME", "").lower()
    workflow = os.getenv("GITHUB_WORKFLOW", "").lower()
    workflow_ref = os.getenv("GITHUB_WORKFLOW_REF", "").lower()
    is_full_validation = (
        workflow == "stockscout full validation"
        or "stockscout_full_validation.yml" in workflow_ref
    )
    return event in FULL_VALIDATION_EVENTS and is_full_validation


def expected_session(now_et: datetime):
    """Use XNYS dates and close times; the existing 16:30 ET floor is retained.

    Schedule delivery time is not session identity. A delayed run before today's
    publication window may only use the previous completed exchange session.
    """
    import exchange_calendars as xcals

    today = pd.Timestamp(now_et.date())
    calendar = xcals.get_calendar("XNYS", start=str((today - timedelta(days=14)).date()),
                                  end=str((today + timedelta(days=14)).date()))
    if not calendar.is_session(today):
        return calendar.date_to_session(today, direction="previous").date()
    cutoff = max(
        calendar.session_close(today).to_pydatetime(),
        now_et.replace(hour=16, minute=30, second=0, microsecond=0),
    )
    if now_et >= cutoff:
        return today.date()
    return calendar.previous_session(today).date()


def validate_prices(price_history, expected):
    spy_date = last_date(price_history.get("SPY"))
    if spy_date != expected:
        raise SystemExit(f"SPY session does not match latest publishable XNYS session: SPY={spy_date}, expected={expected}")

    dates = [d for ticker, frame in price_history.items() if ticker != "SPY" for d in [last_date(frame)] if d is not None]
    if not dates:
        raise SystemExit("No stock session dates in canonical price cache")
    # Even one future bar is not a completed-session input.
    if max(dates) > expected:
        raise SystemExit(f"Price cache includes a later session: {max(dates)} > {expected}")
    mode_date, mode_count = Counter(dates).most_common(1)[0]
    coherent = mode_count / len(dates)
    if mode_date != spy_date:
        raise SystemExit(f"SPY session {spy_date} disagrees with universe modal session {mode_date}")
    if coherent < MIN_COHERENT_COVERAGE:
        raise SystemExit(
            f"Price cache session coherence too low: {mode_count}/{len(dates)} ({coherent:.1%}) on {mode_date}"
        )
    return mode_count, len(dates)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--select", action="store_true", help="Pin the target session before fetching/scoring")
    parser.add_argument("--session", type=date.fromisoformat, help="Verify the cache against the session pinned before the scan")
    args = parser.parse_args()
    now_et = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
    now_minutes = now_et.hour * 60 + now_et.minute
    scheduled = os.getenv("GITHUB_EVENT_NAME", "").lower() == "schedule"
    if now_minutes < EARLIEST_PUBLISH_MINUTES_ET and not (scheduled or manual_backfill_allowed()):
        raise SystemExit(
            f"Refusing publish before completed regular US session: now {now_et.isoformat()}, require >=16:30 ET"
        )
    latest = expected_session(now_et)
    if args.select:
        if args.session is not None:
            parser.error("--select cannot be combined with --session")
        print(f"Selected completed US session {latest} at {now_et.isoformat()}")
        write_session_output(latest)
        return
    if args.session is None:
        parser.error("--session is required for cache validation")
    expected = args.session
    # Only the non-publishing Full Validation caller can finish a pinned scan
    # that crossed the next publication window. Production must remain current.
    if expected > latest or (not manual_backfill_allowed() and expected != latest):
        raise SystemExit(f"Scan timing changed: pinned {expected}, latest publishable {latest}; refusing publication")
    if not PRICE_CACHE.exists():
        raise SystemExit(f"Missing canonical price cache: {PRICE_CACHE}")
    with PRICE_CACHE.open("rb") as fh:
        price_history: dict[str, pd.DataFrame] = pickle.load(fh)
    count, universe = validate_prices(price_history, expected)
    print(f"US session invariant OK: SPY={expected}; now={now_et.isoformat()}; "
          f"universe coherence={count}/{universe} ({count/universe:.1%})")
    write_session_output(expected)


def write_session_output(session: date) -> None:
    if target := os.getenv("GITHUB_OUTPUT"):
        with Path(target).open("a", encoding="utf-8") as fh:
            fh.write(f"session_date={session}\n")


if __name__ == "__main__":
    main()
