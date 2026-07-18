"""Stage 1 variance calibration — the pre-swarm diversity gate.

Per R3/KTD5/KTD10: before spending the full swarm budget, score a small
calibration batch of ideas for how *different from each other* they are, and
signal whether Stage 1 should escalate constraints/temperature and try again
or whether the batch is diverse enough to proceed to the full swarm.

This module owns the SCORING DECISION and the try-counter arithmetic that
decides when the calibration loop stops. It does **not**:

- generate seeds or invoke the swarm Workflow (SKILL.md drives that — this
  module only scores a batch of already-generated idea texts handed to it);
- write ``seeds.json`` or any other run-directory file (the caller/SKILL.md
  owns that; see ``endpoint()`` below, which only *produces* the dict shape
  that gets written).

Per KTD5, calibration and the Stage 4 filter (`filter.py`) share `stats.py`'s
primitives, not decisions, so that "too similar" means the same thing in both
places. Concretely: this module computes its similarity matrix by calling
`filter.similarity_for` directly rather than re-implementing the
corpus-size-adaptive `min_df` fallback that `filter.py` already owns (see
`filter.py`'s `MIN_DF_CORPUS_FLOOR` docstring) — reusing the exact function
guarantees identical numbers by construction, not by coincidence, and avoids
the two stages' notions of "similar" drifting apart if one is tuned later.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

import filter as filt
import stats

# --- Tunable defaults -------------------------------------------------------
# Config, not law — same framing as filter.py's DEFAULT_* constants. Final
# tuning is deferred to the U10 real-data checkpoint.
DEFAULT_FLOOR = 0.40
DEFAULT_MAX_TRIES = 3

# Escalation step sizes SKILL.md applies between calibration tries (documented
# here so the loop's escalation policy has one home; SKILL.md references
# these by name rather than re-deriving them).
DEFAULT_TEMPERATURE_STEP = 0.15
DEFAULT_MAX_TEMPERATURE = 1.0


# --- Similarity (shared primitive, KTD5) ------------------------------------
def similarity_matrix(texts: Sequence[str], *, use_embeddings: bool = False) -> np.ndarray:
    """Pairwise similarity for a calibration batch.

    Delegates to `filter.similarity_for`, which itself composes `stats.py`'s
    `char_tfidf` + `pairwise_similarity` primitives with the corpus-size
    adaptive `min_df` fallback (U2's tier-1 learning: fixed `min_df=2`
    destroys signal on tiny sets). Calling the same function `filter.py` calls
    for its own near-duplicate collapse is what makes KTD5's "shared
    primitives, not decisions" guarantee real rather than aspirational.
    """
    return filt.similarity_for(list(texts), use_embeddings=use_embeddings)


# --- Scoring -----------------------------------------------------------------
def diversity_score(texts: Sequence[str], *, use_embeddings: bool = False) -> dict[str, Any]:
    """Score how mutually different a batch of idea texts is.

    The scalar is the mean isolation across the batch (`stats.isolation_scores`
    averaged over all points), which is algebraically `1 - mean pairwise
    similarity`: 0.0 means every idea is identical to every other, 1.0 means
    every idea is maximally distinct from the rest of the batch. This is a
    composition on `stats.py`'s primitives (KTD5) — a DECISION (what counts as
    "diverse enough"), not a new primitive.

    `cluster_count` is reported as secondary, informational context (composed
    via `filter.cluster_survivors` on the same similarity matrix, agglomerative
    mode) — more clusters is corroborating evidence of variance, but the pass/
    fail verdict rides on the isolation-based `score` alone, mirroring how
    `filter.py` keeps surprisal secondary to isolation.

    Edge cases (a calibration batch can be pathologically small):
    - ``n == 0``: no pairs exist to demonstrate diversity, so the score is
      0.0 (treated as "not diverse", i.e. it will request tightening) rather
      than raising.
    - ``n == 1``: inherits `stats.isolation_scores`'s documented convention of
      treating a lone point as maximally isolated (score 1.0). A singleton
      batch cannot actually be judged for variance, so this is flagged via
      the ``note`` field rather than silently reported as a confident pass.
    """
    n = len(texts)
    if n == 0:
        return {"score": 0.0, "n": 0, "cluster_count": 0, "note": "empty batch: no pairs to compare"}

    similarity = similarity_matrix(texts, use_embeddings=use_embeddings)
    isolation = stats.isolation_scores(similarity)
    score = float(np.mean(isolation)) if isolation.size else 0.0

    note = None
    cluster_count: int
    if n == 1:
        note = (
            "singleton batch: isolation is trivially maximal "
            "(stats.py convention for a lone point), not a meaningful diversity read"
        )
        cluster_count = 1
    else:
        labels = filt.cluster_survivors(
            similarity,
            mode="agglomerative",
            distance_threshold=filt.DEFAULT_CLUSTER_DISTANCE_THRESHOLD,
            hdbscan_min_cluster_size=filt.DEFAULT_HDBSCAN_MIN_CLUSTER_SIZE,
        )
        cluster_count = len({int(label) for label in labels if int(label) != -1}) or len(
            {int(label) for label in labels}
        )

    return {"score": score, "n": n, "cluster_count": cluster_count, "note": note}


def score_batch(
    texts: Sequence[str],
    *,
    floor: float = DEFAULT_FLOOR,
    use_embeddings: bool = False,
) -> dict[str, Any]:
    """`diversity_score` plus the pass/fail verdict against ``floor``.

    Returns the same dict as `diversity_score` with ``floor`` and ``verdict``
    added. ``verdict`` is ``"proceed"`` when ``score >= floor``, else
    ``"tighten"`` — the two outcomes SKILL.md's calibration loop branches on.
    """
    result = diversity_score(texts, use_embeddings=use_embeddings)
    result["floor"] = floor
    result["verdict"] = "proceed" if result["score"] >= floor else "tighten"
    return result


# --- Try-counter / loop termination (KTD10, orchestration.md loop guidance) --
def advance(tries_remaining: int, score_result: dict[str, Any]) -> dict[str, Any]:
    """Apply one calibration-loop step's try-counter arithmetic.

    Per `references/orchestration.md`'s general loop guidance: **decrement
    first, evaluate second**, so a pathological batch (zero-length, singleton,
    or anything else that can't move the score) still consumes a try instead
    of stalling the loop forever. This is the load-bearing arithmetic behind
    KTD10's try cap — same rationale as KTD9's scripted-not-prose budget
    arithmetic, scaled down to the calibration loop's simpler counter.

    Returns ``{"tries_remaining": int, "action": "proceed"|"tighten"|"exhausted"}``:
    - ``"proceed"``: the batch cleared the floor; the loop is done.
    - ``"tighten"``: below floor, and tries remain; escalate and try again.
    - ``"exhausted"``: below floor, and no tries remain; the loop is done
      without ever clearing the floor.
    """
    tries_remaining_after = tries_remaining - 1
    if score_result["verdict"] == "proceed":
        return {"tries_remaining": tries_remaining_after, "action": "proceed"}
    if tries_remaining_after > 0:
        return {"tries_remaining": tries_remaining_after, "action": "tighten"}
    return {"tries_remaining": tries_remaining_after, "action": "exhausted"}


def escalate(constraint_level: int, temperature: float) -> tuple[int, float]:
    """Escalate constraint level and temperature for the next calibration try.

    Constraint level is a simple monotonically-increasing integer SKILL.md
    maps to a tightening rule in `personas.md`'s constraint bank (this module
    does not know what a "level" means beyond its ordinal); temperature steps
    up by `DEFAULT_TEMPERATURE_STEP`, capped at `DEFAULT_MAX_TEMPERATURE`.
    """
    return constraint_level + 1, min(temperature + DEFAULT_TEMPERATURE_STEP, DEFAULT_MAX_TEMPERATURE)


# --- Endpoint metadata (KTD10) ----------------------------------------------
def endpoint(
    *,
    constraint_level: Any,
    temperature: Any,
    best_score: float,
    cleared: bool,
) -> dict[str, Any]:
    """Build the calibration-loop endpoint dict (KTD10's pinned shape).

    ``{constraint_level, temperature, best_score, cleared}`` — the caller
    (SKILL.md) appends this to `seeds.json` on loop exit so a human, and
    blob-retry (U7), can see where calibration landed even when it never
    cleared the floor. This function only builds the dict; it does not touch
    the filesystem (calibrate.py does not own `seeds.json` I/O).
    """
    return {
        "constraint_level": constraint_level,
        "temperature": temperature,
        "best_score": best_score,
        "cleared": bool(cleared),
    }


# --- Batch-sequence runner (testable stand-in for SKILL.md's live loop) -----
def run_calibration(
    batches: Iterable[tuple[Any, Any, Sequence[str]]],
    *,
    floor: float = DEFAULT_FLOOR,
    max_tries: int = DEFAULT_MAX_TRIES,
    use_embeddings: bool = False,
) -> dict[str, Any]:
    """Drive the calibration try-loop over a pre-supplied sequence of batches.

    Each item of ``batches`` is ``(constraint_level, temperature, texts)`` — one
    already-generated calibration batch, as if produced by a size-N swarm
    invocation at that escalation level. This function does **not** generate
    seeds or call `Workflow(...)` itself; SKILL.md owns that live loop (it has
    to interleave agent spawns between tries, which this module cannot do).
    This is the pure-Python reference implementation of the try-counter
    arithmetic and endpoint bookkeeping that SKILL.md's prose loop follows —
    exposed here so that arithmetic is unit-tested rather than trusted to
    prose (same rationale as KTD9), and so a scripted dry-run harness (in the
    style of U7's blob-retry tests) can exercise the loop end-to-end without a
    live Workflow.

    Stops as soon as a batch clears ``floor``, or once ``max_tries`` batches
    have been consumed (every batch in ``batches`` consumes a try, per
    "decrement first" — including a zero-length or singleton one), whichever
    comes first. Iterating past ``max_tries`` batches in ``batches`` past the
    point of exhaustion is a caller bug, not this function's concern; it never
    reads beyond the batch that exhausts the counter.

    Returns the `endpoint()` dict for whichever batch had the best score seen
    (the last batch if it cleared the floor; the best-scoring batch overall if
    tries ran out first), plus ``tries_used`` for observability.
    """
    tries_remaining = max_tries
    best_score = 0.0
    best_level: Any = None
    best_temperature: Any = None
    cleared = False
    tries_used = 0

    for constraint_level, temperature, texts in batches:
        result = score_batch(texts, floor=floor, use_embeddings=use_embeddings)
        step = advance(tries_remaining, result)
        tries_remaining = step["tries_remaining"]
        tries_used += 1

        if result["score"] > best_score or best_level is None:
            best_score = result["score"]
            best_level = constraint_level
            best_temperature = temperature

        if step["action"] == "proceed":
            cleared = True
            break
        if step["action"] == "exhausted":
            break
        # action == "tighten": consume the next batch in the sequence.

    return {
        **endpoint(
            constraint_level=best_level,
            temperature=best_temperature,
            best_score=best_score,
            cleared=cleared,
        ),
        "tries_used": tries_used,
    }


# --- CLI ---------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stage 1 variance calibration: score one batch of idea texts."
    )
    parser.add_argument("--ideas", help="path to a batch file shaped like ideas.json ({ideas: [{text, ...}]})")
    parser.add_argument("--floor", type=float, default=DEFAULT_FLOOR)
    parser.add_argument(
        "--fallback-embeddings",
        action="store_true",
        help="OFF by default; same escape hatch flag as filter.py, kept consistent (KTD5).",
    )
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)
    if not args.ideas:
        raise SystemExit("calibrate.py: --ideas is required")

    ideas = filt.load_ideas(Path(args.ideas))
    texts = [idea.text for idea in ideas]
    result = score_batch(texts, floor=args.floor, use_embeddings=args.fallback_embeddings)
    print(json.dumps(result, indent=2))
    print(
        f"calibrate.py: score={result['score']:.3f} floor={result['floor']} "
        f"verdict={result['verdict']} (n={result['n']}, clusters={result['cluster_count']})",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
