"""Scripted dry-run harness for the U7 blob-retry loop (Stage 4 -> Stage 1).

Blob retry itself is SKILL.md prose (KTD9's rationale extends here: an LLM
loop should not be trusted to track try-cap/counter bookkeeping in prose
alone), so there is no `blob_retry.py` module to import. Instead this file
defines a small local `run_blob_retry` driver that encodes exactly the
mechanics `references/orchestration.md`'s Blob Retry (U7) section describes
-- escalate (reusing `calibrate.escalate`), decrement the try-counter first,
spend the *real* shared per-run counter via `estimate.py`, then consult a
stubbed swarm+filter outcome -- and exercises it against `estimate.py`'s
real `spend`/`check` functions with a mocked "swarm" that returns blob-only
(`"no_outliers"`) ideas for a controlled number of attempts.

Maps to the plan doc's U7 test scenarios:
1. AE1: zero outliers + counter allowing spawns -> re-run with escalated
   constraints.
2. Try/counter bound: retries stop at whichever limit (try cap or shared
   counter) is hit first; no infinite loop.
3. Context captured: the outcome report carries calibration's `cleared` flag
   and the run's yield/health telemetry.
4. This whole file is the "scripted dry-run harness that stubs the swarm".
"""

from __future__ import annotations

import calibrate as cal
import estimate


# --- Local test harness: the U7 loop, encoded for testability ---------------
def run_blob_retry(
    run_dir,
    swarm_stub,
    *,
    constraint_level,
    temperature,
    swarm_size,
    max_tries,
    hard_ceiling=estimate.DEFAULT_HARD_CEILING,
):
    """Drive the blob-retry loop exactly as orchestration.md's U7 section
    describes: escalate, decrement the try-counter first, spend the shared
    counter before anything else, then run the (stubbed) swarm+filter.

    `swarm_stub(constraint_level, temperature)` stands in for "re-run the
    swarm workflow, then filter.py" and returns
    `{"status": "ok" | "no_outliers", "scheduled": int, "returned": int}` --
    the same shape `filter.py`'s `outliers.json` plus `ideas.json`'s yield
    telemetry carry in a real run.

    Returns `{stopped_by, retries_used, constraint_level, temperature,
    last_yield}` -- `stopped_by` is `"found"`, `"tries"`, or `"counter"`,
    whichever ended the loop.
    """
    tries_remaining = max_tries
    retries_used = 0
    last_yield = None
    stopped_by = None

    while True:
        constraint_level, temperature = cal.escalate(constraint_level, temperature)
        tries_remaining -= 1
        retries_used += 1

        spend_result = estimate.spend(run_dir, swarm_size, hard_ceiling=hard_ceiling, stage="retry")
        if not spend_result.allowed:
            stopped_by = "counter"
            break

        outcome = swarm_stub(constraint_level, temperature)
        last_yield = {"scheduled": outcome["scheduled"], "returned": outcome["returned"]}

        if outcome["status"] == "ok":
            stopped_by = "found"
            break
        if tries_remaining <= 0:
            stopped_by = "tries"
            break

    return {
        "stopped_by": stopped_by,
        "retries_used": retries_used,
        "constraint_level": constraint_level,
        "temperature": temperature,
        "last_yield": last_yield,
    }


def build_outcome_report(retry_result, calibration_endpoint):
    """The `report.md` outcome-report fields KTD10/R17 require on exhaustion."""
    return {
        "outliers_found": retry_result["stopped_by"] == "found",
        "stopped_by": retry_result["stopped_by"],
        "retries_used": retry_result["retries_used"],
        "calibration_cleared": calibration_endpoint["cleared"],
        "yield": retry_result["last_yield"],
    }


# --- Stub swarms --------------------------------------------------------------
def _always_blob_stub(scheduled=20, returned=18):
    def stub(_constraint_level, _temperature):
        return {"status": "no_outliers", "scheduled": scheduled, "returned": returned}

    return stub


def _blob_until_nth_stub(n, scheduled=20, returned=18):
    """Returns "no_outliers" for the first n-1 calls, then "ok"."""
    calls = {"count": 0}

    def stub(_constraint_level, _temperature):
        calls["count"] += 1
        status = "ok" if calls["count"] >= n else "no_outliers"
        return {"status": status, "scheduled": scheduled, "returned": returned}

    return stub


# --- 1. AE1: escalate and re-run while the counter allows --------------------
def test_zero_outliers_with_counter_headroom_retries_with_escalated_constraints(tmp_path):
    run_dir = tmp_path / "run-ae1"
    seen = []

    def stub(constraint_level, temperature):
        seen.append((constraint_level, temperature))
        return {"status": "ok", "scheduled": 20, "returned": 20} if len(seen) >= 2 else {
            "status": "no_outliers",
            "scheduled": 20,
            "returned": 20,
        }

    result = run_blob_retry(
        run_dir, stub, constraint_level=0, temperature=0.5, swarm_size=20, max_tries=5, hard_ceiling=200
    )

    assert result["stopped_by"] == "found"
    assert result["retries_used"] == 2
    # Each retry escalated constraint level and raised temperature (calibrate.escalate).
    assert seen[0][0] == 1 and seen[1][0] == 2
    assert seen[1][1] > seen[0][1]


# --- 2. Try/counter bound: no infinite loop -----------------------------------
def test_retries_stop_at_the_try_cap_when_counter_has_headroom(tmp_path):
    run_dir = tmp_path / "run-trycap"
    result = run_blob_retry(
        run_dir,
        _always_blob_stub(),
        constraint_level=0,
        temperature=0.5,
        swarm_size=5,
        max_tries=3,
        hard_ceiling=1000,
    )
    assert result["stopped_by"] == "tries"
    assert result["retries_used"] == 3


def test_retries_stop_at_the_shared_counter_before_the_try_cap(tmp_path):
    run_dir = tmp_path / "run-counter"
    # Ceiling only has room for 2 retries of size 5 before a 3rd is denied,
    # even though max_tries would allow 5.
    result = run_blob_retry(
        run_dir,
        _always_blob_stub(),
        constraint_level=0,
        temperature=0.5,
        swarm_size=5,
        max_tries=5,
        hard_ceiling=10,
    )
    assert result["stopped_by"] == "counter"
    assert result["retries_used"] == 3  # 2 successful spends + the denied 3rd attempt


def test_shared_counter_denial_stops_the_loop_even_with_zero_tries_used_yet(tmp_path):
    run_dir = tmp_path / "run-preexhausted"
    # Another stage already spent the whole ceiling before blob retry starts.
    estimate.spend(run_dir, 10, hard_ceiling=10, stage="swarm")

    result = run_blob_retry(
        run_dir,
        _always_blob_stub(),
        constraint_level=0,
        temperature=0.5,
        swarm_size=5,
        max_tries=5,
        hard_ceiling=10,
    )
    assert result["stopped_by"] == "counter"
    assert result["retries_used"] == 1


# --- 3. Context captured: outcome report carries calibration + yield --------
def test_outcome_report_on_exhaustion_carries_calibration_cleared_and_yield(tmp_path):
    run_dir = tmp_path / "run-context"
    result = run_blob_retry(
        run_dir,
        _always_blob_stub(scheduled=20, returned=14),
        constraint_level=0,
        temperature=0.5,
        swarm_size=5,
        max_tries=2,
        hard_ceiling=1000,
    )
    calibration_endpoint = cal.endpoint(constraint_level=0, temperature=0.5, best_score=0.2, cleared=False)
    report = build_outcome_report(result, calibration_endpoint)

    assert report["outliers_found"] is False
    assert report["stopped_by"] == "tries"
    assert report["calibration_cleared"] is False
    assert report["yield"] == {"scheduled": 20, "returned": 14}


def test_outcome_report_when_a_retry_succeeds_reports_outliers_found(tmp_path):
    run_dir = tmp_path / "run-success"
    result = run_blob_retry(
        run_dir,
        _blob_until_nth_stub(2),
        constraint_level=0,
        temperature=0.5,
        swarm_size=5,
        max_tries=5,
        hard_ceiling=1000,
    )
    calibration_endpoint = cal.endpoint(constraint_level=1, temperature=0.6, best_score=0.5, cleared=True)
    report = build_outcome_report(result, calibration_endpoint)

    assert report["outliers_found"] is True
    assert report["calibration_cleared"] is True


# --- 4. Every retry consumes a try AND the shared counter, decrement-first --
def test_every_iteration_spends_the_shared_counter_regardless_of_outcome(tmp_path):
    run_dir = tmp_path / "run-ledger"
    run_blob_retry(
        run_dir,
        _always_blob_stub(),
        constraint_level=0,
        temperature=0.5,
        swarm_size=7,
        max_tries=3,
        hard_ceiling=1000,
    )
    # All 3 retries spent 7 agents each -- ledger reflects every attempt, not
    # just the last one, and each spend is tagged "retry".
    check = estimate.check(run_dir, 0, hard_ceiling=1000)
    assert check.count == 21
