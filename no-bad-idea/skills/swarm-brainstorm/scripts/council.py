"""Council tally — deterministic Borda scoring over council.workflow.js's output.

``council.workflow.js`` runs the two-round deliberation (independent round-1
nominations, then round-2 final ballots cast after seeing every round-1
argument) and returns its raw result; the calling skill persists that
verbatim into ``council.json`` alongside the ``candidates`` list it fanned
the workflow out over. This module owns everything downstream of that: it
never talks to an agent or a model, it only reads ``council.json`` and
computes a tally from what is already on disk (mirroring how ``filter.py``
is a pure post-processing step over ``ideas.json``, and ``estimate.py`` owns
the ledger arithmetic rather than trusting prose).

- ``validate_ballot`` — defensively cleans one round-2 ballot (unknown ids,
  duplicate ids, wrong length) before it is allowed to contribute any Borda
  points. Never raises; a ballot that cannot be salvaged into exactly 3
  distinct known ids is dropped (contributes nothing), with a warning
  recorded, not a crash.
- ``compute_tally`` — Borda count (rank 1/2/3 -> 3/2/1 points) over every
  *validated* round-2 ballot only. Round-1 nominations are never scored —
  they exist purely to inform round 2 (see council.workflow.js /
  references/council.md for why).
- ``rank_candidate_ids`` — the tie-break chain: higher borda -> more firsts
  -> more seconds -> higher candidate ``rank_score`` (missing -> 0.0) ->
  lexicographic id ascending. Fully deterministic — two runs over the same
  input produce byte-identical output.
- ``tally_run`` / the ``tally`` CLI subcommand — reads ``council.json`` from
  a run directory, computes everything above, and writes ``tally``, ``top3``,
  ``method``, and (merged, not overwritten) ``warnings`` back into the same
  file.

All threshold-ish values (the point schedule, the tie-break order) are
config, exposed as module constants rather than hardcoded inline in the
scoring logic, matching this skill's other scripts.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable

# --- Config, not hardcoded law ----------------------------------------------
POINTS = (3, 2, 1)  # rank 1 -> 3 points, rank 2 -> 2 points, rank 3 -> 1 point
BALLOT_LENGTH = len(POINTS)
TIEBREAK_ORDER = ("borda", "firsts", "seconds", "rank_score", "id")

COUNCIL_FILENAME = "council.json"


# --- IO ----------------------------------------------------------------------
def _council_path(run_dir: Path | str) -> Path:
    return Path(run_dir) / COUNCIL_FILENAME


def load_council(run_dir: Path | str) -> dict[str, Any]:
    path = _council_path(run_dir)
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object at the top level")
    return data


def _write_council(run_dir: Path | str, data: dict[str, Any]) -> None:
    path = _council_path(run_dir)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n")


# --- Candidate lookups --------------------------------------------------------
def _candidate_ids(candidates: Iterable[Any]) -> list[str]:
    ids: list[str] = []
    for c in candidates:
        if isinstance(c, dict) and isinstance(c.get("id"), str) and c["id"]:
            ids.append(c["id"])
    return ids


def _rank_scores(candidates: Iterable[Any]) -> dict[str, float]:
    """Map candidate id -> rank_score, defaulting a missing/non-numeric value to 0.0."""
    scores: dict[str, float] = {}
    for c in candidates:
        if not isinstance(c, dict) or not isinstance(c.get("id"), str):
            continue
        raw = c.get("rank_score")
        scores[c["id"]] = float(raw) if isinstance(raw, (int, float)) else 0.0
    return scores


# --- Ballot validation (unknown ids, duplicates, wrong length) --------------
def validate_ballot(
    ballot: Any,
    candidate_ids: list[str],
    *,
    councilor: str,
    warnings: list[str],
) -> list[str] | None:
    """Return a cleaned ballot of exactly ``BALLOT_LENGTH`` distinct known ids, or None.

    Defensive in every direction — this never raises, and a malformed ballot
    is always survivable for the run as a whole (it just contributes zero
    Borda points and is noted in ``warnings``, exactly like an abstention):

    - not a list at all -> dropped.
    - duplicate ids -> later duplicates are removed, order preserved.
    - unknown ids (not in ``candidate_ids``) -> removed.
    - fewer than ``BALLOT_LENGTH`` distinct known ids remain after the above
      -> dropped (there is no principled way to award partial-ballot Borda
      points, so this is a full drop, not a partial score).
    - more than ``BALLOT_LENGTH`` remain (a wrong-length ballot that slipped
      past the schema, e.g. from a non-compliant model) -> truncated to the
      first ``BALLOT_LENGTH``.

    Every branch that discards or mutates data appends a one-line note to
    ``warnings`` naming the councilor, so "the tally ran but why does this
    ballot look different" is always answerable from the written-back file.
    """
    label = councilor or "(unknown councilor)"

    if not isinstance(ballot, list):
        warnings.append(f"{label}: ballot missing or not a list; dropped (treated as abstained).")
        return None

    known_id_set = set(candidate_ids)
    deduped: list[str] = []
    seen: set[str] = set()
    had_duplicate = False
    for entry in ballot:
        if not isinstance(entry, str):
            continue
        if entry in seen:
            had_duplicate = True
            continue
        seen.add(entry)
        deduped.append(entry)
    if had_duplicate:
        warnings.append(f"{label}: ballot contained duplicate id(s); later duplicates removed.")

    unknown = [entry for entry in deduped if entry not in known_id_set]
    if unknown:
        warnings.append(
            f"{label}: ballot contained unknown id(s) {sorted(set(unknown))}; removed."
        )
    cleaned = [entry for entry in deduped if entry in known_id_set]

    if len(cleaned) < BALLOT_LENGTH:
        warnings.append(
            f"{label}: ballot has only {len(cleaned)} valid distinct id(s) after validation "
            f"(need {BALLOT_LENGTH}); dropped (treated as abstained)."
        )
        return None

    if len(cleaned) > BALLOT_LENGTH:
        warnings.append(
            f"{label}: ballot has {len(cleaned)} valid distinct id(s) after validation "
            f"(expected {BALLOT_LENGTH}); truncated to the first {BALLOT_LENGTH}."
        )
        cleaned = cleaned[:BALLOT_LENGTH]

    return cleaned


# --- Borda tally --------------------------------------------------------------
def compute_tally(
    candidates: list[Any],
    round2: list[Any],
    *,
    warnings: list[str],
) -> dict[str, dict[str, int]]:
    """Borda-count every validated round-2 ballot. Round-1 is never scored.

    Returns ``{id: {"borda": int, "firsts": int, "seconds": int, "thirds": int}}``
    with an entry for every candidate id, even one that received zero votes —
    the tally is meant to be read as a complete scoreboard, not a sparse list
    of only the candidates someone voted for.
    """
    candidate_ids = _candidate_ids(candidates)
    tally: dict[str, dict[str, int]] = {
        cid: {"borda": 0, "firsts": 0, "seconds": 0, "thirds": 0} for cid in candidate_ids
    }

    for entry in round2 if isinstance(round2, list) else []:
        if not isinstance(entry, dict):
            warnings.append("round2 entry is not an object; skipped (treated as abstained).")
            continue
        councilor = entry.get("councilor")
        councilor_label = councilor if isinstance(councilor, str) and councilor else "(unnamed councilor)"
        cleaned = validate_ballot(
            entry.get("ballot"), candidate_ids, councilor=councilor_label, warnings=warnings
        )
        if cleaned is None:
            continue
        for position, cid in enumerate(cleaned):
            points = POINTS[position]
            tally[cid]["borda"] += points
            if position == 0:
                tally[cid]["firsts"] += 1
            elif position == 1:
                tally[cid]["seconds"] += 1
            else:
                tally[cid]["thirds"] += 1

    return tally


def _sort_key(cid: str, tally: dict[str, dict[str, int]], rank_scores: dict[str, float]):
    row = tally.get(cid, {"borda": 0, "firsts": 0, "seconds": 0, "thirds": 0})
    # Descending on borda/firsts/seconds/rank_score, ascending on id -- negate
    # the numeric fields so a single ascending sort expresses the whole chain.
    return (
        -row["borda"],
        -row["firsts"],
        -row["seconds"],
        -rank_scores.get(cid, 0.0),
        cid,
    )


def rank_candidate_ids(
    candidates: list[Any],
    tally: dict[str, dict[str, int]],
) -> list[str]:
    """Order every candidate id by the pinned tie-break chain (``TIEBREAK_ORDER``)."""
    candidate_ids = _candidate_ids(candidates)
    rank_scores = _rank_scores(candidates)
    return sorted(candidate_ids, key=lambda cid: _sort_key(cid, tally, rank_scores))


def _validated_ballots_by_councilor(
    candidates: list[Any], round2: list[Any]
) -> dict[str, list[str]]:
    """Re-derive each councilor's validated ballot, for attributing top3 justifications.

    Runs the same validation as ``compute_tally`` but discards warnings (the
    caller already collected them once) — used only to decide which
    councilors' justifications get attached to a top3 entry, i.e. only
    ballots that actually counted toward the score.
    """
    candidate_ids = _candidate_ids(candidates)
    out: dict[str, list[str]] = {}
    scratch: list[str] = []
    for entry in round2 if isinstance(round2, list) else []:
        if not isinstance(entry, dict):
            continue
        councilor = entry.get("councilor")
        if not isinstance(councilor, str) or not councilor:
            continue
        cleaned = validate_ballot(entry.get("ballot"), candidate_ids, councilor=councilor, warnings=scratch)
        if cleaned is not None:
            out[councilor] = cleaned
    return out


def build_top3(
    candidates: list[Any],
    round2: list[Any],
    tally: dict[str, dict[str, int]],
    ranked_ids: list[str],
) -> list[dict[str, Any]]:
    """Top-3 (or fewer, if the candidate pool is smaller) ranked ids with justifications.

    ``justifications`` maps councilor -> that councilor's round-2
    justification text, included only for councilors whose *validated*
    ballot contains this id (an invalid/dropped ballot contributes neither
    points nor a justification).
    """
    ballots_by_councilor = _validated_ballots_by_councilor(candidates, round2)
    justification_by_councilor: dict[str, str] = {}
    for entry in round2 if isinstance(round2, list) else []:
        if not isinstance(entry, dict):
            continue
        councilor = entry.get("councilor")
        if not isinstance(councilor, str) or not councilor:
            continue
        justification = entry.get("justification")
        justification_by_councilor[councilor] = justification if isinstance(justification, str) else ""

    top: list[dict[str, Any]] = []
    for cid in ranked_ids[:3]:
        justifications = {
            councilor: justification_by_councilor.get(councilor, "")
            for councilor, ballot in ballots_by_councilor.items()
            if cid in ballot
        }
        top.append(
            {
                "id": cid,
                "borda": tally.get(cid, {}).get("borda", 0),
                "justifications": justifications,
            }
        )
    return top


# --- Orchestration over one council.json ------------------------------------
def tally_council(data: dict[str, Any]) -> dict[str, Any]:
    """Pure computation over an already-loaded ``council.json`` dict.

    Returns a new dict — the same top-level keys as the input, plus/replacing
    ``tally``, ``top3``, ``method``, and ``warnings`` (existing warnings are
    preserved and new ones appended, never dropped).
    """
    candidates = data.get("candidates") if isinstance(data.get("candidates"), list) else []
    round1 = data.get("round1") if isinstance(data.get("round1"), list) else []
    round2 = data.get("round2") if isinstance(data.get("round2"), list) else []

    warnings: list[str] = list(data.get("warnings") or [])
    if not candidates:
        warnings.append("council.json has no candidates; tally is empty.")

    tally = compute_tally(candidates, round2, warnings=warnings)
    ranked_ids = rank_candidate_ids(candidates, tally)
    top3 = build_top3(candidates, round2, tally, ranked_ids)

    result = dict(data)
    result["candidates"] = candidates
    result["round1"] = round1
    result["round2"] = round2
    result["tally"] = tally
    result["top3"] = top3
    result["method"] = {"points": list(POINTS), "tiebreak": list(TIEBREAK_ORDER)}
    result["warnings"] = warnings
    return result


def tally_run(run_dir: Path | str) -> dict[str, Any]:
    """Read, tally, and write back ``council.json`` in ``run_dir``. Returns the written dict."""
    data = load_council(run_dir)
    result = tally_council(data)
    _write_council(run_dir, result)
    return result


# --- CLI -----------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Council stage: deterministic Borda tally over council.json's round-2 ballots."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    tally_p = sub.add_parser(
        "tally", help="Read <run-dir>/council.json, compute the Borda tally, write it back."
    )
    tally_p.add_argument("--run-dir", required=True)

    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)

    if args.command == "tally":
        result = tally_run(args.run_dir)
    else:  # pragma: no cover - argparse `required=True` prevents this
        build_arg_parser().error("unknown command")
        return 2

    print(json.dumps({"tally": result["tally"], "top3": result["top3"], "warnings": result["warnings"]}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
