"""Tests for the Stage 1 variance calibration loop (`calibrate.py`, U6).

These map 1:1 to the plan doc's U6 test scenarios:

1. Below floor: near-identical ideas -> "tighten".
2. Above floor: a diverse batch -> "proceed".
3. Shared-primitive consistency (KTD5): calibration and `filter.py` compute
   identical similarity on the same input.
4. Termination: the try-counter decrements on every batch, including a
   zero/singleton one, so the loop cannot run forever.
5. Endpoint metadata: the final `{constraint_level, temperature, best_score,
   cleared}` dict shape is correct.
"""

import numpy as np

import calibrate as cal
import filter as filt
import stats


# --- Fixtures ----------------------------------------------------------------
# Near-verbatim variants of one idea: high pairwise similarity -> low diversity.
NEAR_IDENTICAL_BATCH = [
    "Install solar powered water pumps in remote villages to help farmers.",
    "Install solar powered water pumps in remote villages to help farmers!",
    "Install solar-powered water pumps in remote villages to help farmers.",
    "Install solar powered water pumps in remote villages to help the farmers.",
    "Install solar powered water pumps in remote villages to assist farmers.",
    "Install solar powered water pumps near remote villages to help farmers.",
]

# Lexically unrelated ideas across different domains: low pairwise similarity
# -> high diversity.
DIVERSE_BATCH = [
    "Launch a fleet of kite-mounted turbines to harvest jet-stream wind energy.",
    "Train octopi to inspect underwater pipeline welds for leaks.",
    "Convert abandoned coal mines into geothermal battery storage caverns.",
    "3D-print emergency shelters from compressed desert sand at disaster sites.",
    "Use bioluminescent algae panels to light rural roads without electricity.",
    "Repurpose retired shipping containers as modular vertical mushroom farms.",
]


# --- 1. Below floor ----------------------------------------------------------
def test_near_identical_batch_scores_below_floor_and_requests_tighten():
    result = cal.score_batch(NEAR_IDENTICAL_BATCH, floor=cal.DEFAULT_FLOOR)
    assert result["score"] < result["floor"]
    assert result["verdict"] == "tighten"


# --- 2. Above floor -----------------------------------------------------------
def test_diverse_batch_scores_above_floor_and_proceeds():
    result = cal.score_batch(DIVERSE_BATCH, floor=cal.DEFAULT_FLOOR)
    assert result["score"] >= result["floor"]
    assert result["verdict"] == "proceed"


def test_diverse_batch_scores_higher_than_near_identical_batch():
    diverse = cal.diversity_score(DIVERSE_BATCH)
    near = cal.diversity_score(NEAR_IDENTICAL_BATCH)
    assert diverse["score"] > near["score"]


# --- 3. Shared-primitive consistency (KTD5) -----------------------------------
def test_calibration_similarity_matches_filter_similarity_on_shared_fixture():
    # calibrate.similarity_matrix must produce IDENTICAL numbers to the
    # similarity filter.py's own dedup step computes, on the same input —
    # this is KTD5's "share primitives, not decisions" made concrete.
    texts = [idea for idea in DIVERSE_BATCH] + [idea for idea in NEAR_IDENTICAL_BATCH]
    calibration_sim = cal.similarity_matrix(texts)
    filter_sim = filt.similarity_for(texts, use_embeddings=False)
    assert np.array_equal(calibration_sim, filter_sim)


def test_calibration_and_filter_call_the_same_stats_primitives():
    # Both modules vectorize with stats.char_tfidf and score similarity with
    # stats.pairwise_similarity -- not independent reimplementations. Mirror
    # filter.py's own corpus-size-adaptive min_df choice (U2's tier-1
    # learning) to build the "expected" matrix directly from stats.py.
    texts = NEAR_IDENTICAL_BATCH
    effective_min_df = stats.DEFAULT_MIN_DF if len(texts) >= filt.MIN_DF_CORPUS_FLOOR else 1
    matrix, _ = stats.char_tfidf(texts, min_df=effective_min_df)
    expected = stats.pairwise_similarity(matrix)
    actual = cal.similarity_matrix(texts)
    assert np.allclose(actual, expected)


# --- 4. Termination ------------------------------------------------------------
def test_try_counter_decrements_on_every_batch_including_zero_and_singleton():
    # A pathological sequence: an empty batch, then a singleton, then another
    # near-identical (still-tightening) batch. None of these ever clears the
    # floor except the singleton (which trivially "passes" per stats.py's
    # isolation convention) -- so exercise a run that stays below floor the
    # whole way to prove every batch, including the degenerate ones, consumes
    # a try.
    batches = [
        (0, 0.5, []),  # zero-length batch
        (1, 0.6, NEAR_IDENTICAL_BATCH),  # still below floor
        (2, 0.7, NEAR_IDENTICAL_BATCH),  # still below floor
    ]
    result = cal.run_calibration(batches, floor=cal.DEFAULT_FLOOR, max_tries=3)
    assert result["tries_used"] == 3
    assert result["cleared"] is False


def test_try_counter_never_exceeds_max_tries_even_with_more_batches_available():
    # Loop must stop at max_tries even though more (still-failing) batches
    # are available in the sequence -- proves it terminates rather than
    # running forever on a persistently-below-floor input.
    endless_failing_batches = (
        (level, 0.5 + 0.1 * level, NEAR_IDENTICAL_BATCH) for level in range(50)
    )
    result = cal.run_calibration(endless_failing_batches, floor=cal.DEFAULT_FLOOR, max_tries=3)
    assert result["tries_used"] == 3
    assert result["cleared"] is False


def test_advance_decrements_first_then_evaluates_on_a_singleton_batch():
    # A singleton batch trivially scores 1.0 (proceeds), but the important
    # invariant under test is that the try-counter still decrements even on
    # this degenerate input -- decrement first, evaluate second.
    score_result = cal.score_batch(["a single lonely idea"], floor=cal.DEFAULT_FLOOR)
    step = cal.advance(tries_remaining=2, score_result=score_result)
    assert step["tries_remaining"] == 1


def test_advance_reaches_exhausted_without_ever_clearing_the_floor():
    below_floor_result = cal.score_batch(NEAR_IDENTICAL_BATCH, floor=cal.DEFAULT_FLOOR)
    step = cal.advance(tries_remaining=1, score_result=below_floor_result)
    assert step["tries_remaining"] == 0
    assert step["action"] == "exhausted"


def test_run_calibration_stops_as_soon_as_a_batch_clears_the_floor():
    batches = [
        (0, 0.5, NEAR_IDENTICAL_BATCH),  # tighten
        (1, 0.65, DIVERSE_BATCH),  # proceed -- loop should stop here
        (2, 0.8, NEAR_IDENTICAL_BATCH),  # must never be reached
    ]
    result = cal.run_calibration(batches, floor=cal.DEFAULT_FLOOR, max_tries=5)
    assert result["tries_used"] == 2
    assert result["cleared"] is True
    assert result["constraint_level"] == 1
    assert result["temperature"] == 0.65


# --- 5. Endpoint metadata ------------------------------------------------------
def test_endpoint_shape_has_exactly_the_pinned_keys():
    result = cal.endpoint(constraint_level=2, temperature=0.7, best_score=0.55, cleared=True)
    assert result == {
        "constraint_level": 2,
        "temperature": 0.7,
        "best_score": 0.55,
        "cleared": True,
    }


def test_run_calibration_endpoint_when_never_cleared_reports_best_seen_and_cleared_false():
    batches = [
        (0, 0.5, NEAR_IDENTICAL_BATCH),
        (1, 0.6, NEAR_IDENTICAL_BATCH),
    ]
    result = cal.run_calibration(batches, floor=cal.DEFAULT_FLOOR, max_tries=2)
    assert result["cleared"] is False
    assert result["constraint_level"] in (0, 1)
    assert isinstance(result["best_score"], float)
    assert result["best_score"] < cal.DEFAULT_FLOOR


def test_run_calibration_endpoint_records_the_clearing_batch_when_it_clears():
    batches = [(0, 0.5, DIVERSE_BATCH)]
    result = cal.run_calibration(batches, floor=cal.DEFAULT_FLOOR, max_tries=3)
    assert result["cleared"] is True
    assert result["constraint_level"] == 0
    assert result["temperature"] == 0.5
    assert result["best_score"] >= cal.DEFAULT_FLOOR


# --- Edge cases ---------------------------------------------------------------
def test_empty_batch_does_not_crash_and_requests_tighten():
    result = cal.score_batch([])
    assert result["n"] == 0
    assert result["verdict"] == "tighten"


def test_singleton_batch_is_flagged_with_a_note():
    result = cal.score_batch(["one lone idea about vertical farms"])
    assert result["n"] == 1
    assert result["note"] is not None
