"""Tests for the Council stage's deterministic Borda tally (council.py).

Scenarios: Borda arithmetic; one fixture per tie-break level (borda tie
broken by firsts; firsts tie broken by seconds; full tie broken by
rank_score; rank_score tie broken by id); invalid/duplicate/unknown-id
ballots surviving as warnings rather than crashes; abstention handling;
a CLI round-trip on a tmp_path council.json; and byte-determinism across two
runs over the same input.
"""

import json

import council


# --- Fixture helpers ---------------------------------------------------------
def make_candidates(ids_and_scores):
    """ids_and_scores: list of (id, rank_score) or bare id (rank_score omitted)."""
    candidates = []
    for item in ids_and_scores:
        if isinstance(item, tuple):
            cid, rank_score = item
            candidates.append({"id": cid, "kind": "outlier", "title": cid, "text": f"idea {cid}", "rank_score": rank_score})
        else:
            candidates.append({"id": item, "kind": "outlier", "title": item, "text": f"idea {item}"})
    return candidates


def ballot_entry(councilor, ballot, justification="because"):
    return {"councilor": councilor, "ballot": ballot, "justification": justification}


# --- 1. Borda arithmetic -----------------------------------------------------
def test_borda_points_are_3_2_1_for_a_single_clean_ballot():
    candidates = make_candidates(["A", "B", "C"])
    round2 = [ballot_entry("c1", ["A", "B", "C"])]
    warnings = []
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    assert tally == {
        "A": {"borda": 3, "firsts": 1, "seconds": 0, "thirds": 0},
        "B": {"borda": 2, "firsts": 0, "seconds": 1, "thirds": 0},
        "C": {"borda": 1, "firsts": 0, "seconds": 0, "thirds": 1},
    }
    assert warnings == []


def test_borda_sums_across_multiple_ballots():
    candidates = make_candidates(["A", "B", "C"])
    round2 = [
        ballot_entry("c1", ["A", "B", "C"]),
        ballot_entry("c2", ["B", "A", "C"]),
        ballot_entry("c3", ["A", "C", "B"]),
    ]
    warnings = []
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    # A: 3(c1)+2(c2)+3(c3)=8, firsts=2 (c1,c3), seconds=1(c2)
    assert tally["A"] == {"borda": 8, "firsts": 2, "seconds": 1, "thirds": 0}
    # B: 2(c1)+3(c2)+1(c3)=6, firsts=1(c2), seconds=1(c1), thirds=1(c3)
    assert tally["B"] == {"borda": 6, "firsts": 1, "seconds": 1, "thirds": 1}
    # C: 1(c1)+1(c2)+2(c3)=4, firsts=0, seconds=1(c3), thirds=2(c1,c2)
    assert tally["C"] == {"borda": 4, "firsts": 0, "seconds": 1, "thirds": 2}
    assert warnings == []


def test_a_candidate_with_zero_votes_still_appears_in_the_tally():
    candidates = make_candidates(["A", "B", "C", "D"])
    round2 = [ballot_entry("c1", ["A", "B", "C"])]
    tally = council.compute_tally(candidates, round2, warnings=[])
    assert tally["D"] == {"borda": 0, "firsts": 0, "seconds": 0, "thirds": 0}


# --- 2. Tie-break chain: one fixture per level --------------------------------
def test_tiebreak_level_1_borda_tie_broken_by_firsts():
    # A and B end up tied on borda (8) after 4 ballots; A has more firsts (2 vs 1).
    candidates = make_candidates([("A", 0.5), ("B", 0.9), ("C", 0.1)])
    round2 = [
        ballot_entry("c1", ["A", "B", "C"]),
        ballot_entry("c2", ["A", "C", "B"]),
        ballot_entry("c3", ["C", "B", "A"]),
        ballot_entry("c4", ["B", "C", "A"]),
    ]
    warnings = []
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    assert tally["A"]["borda"] == tally["B"]["borda"] == 8
    assert tally["A"]["firsts"] > tally["B"]["firsts"]
    ranked = council.rank_candidate_ids(candidates, tally)
    assert ranked.index("A") < ranked.index("B")


def test_tiebreak_level_2_firsts_tie_broken_by_seconds():
    # D and E both end up with borda=2, firsts=0 (F always takes 1st), but D
    # is seconded once and E never is -- D outranks E on seconds.
    candidates = make_candidates(["D", "E", "F", "G"])
    round2 = [
        ballot_entry("x1", ["F", "D", "E"]),
        ballot_entry("x2", ["F", "G", "E"]),
    ]
    warnings = []
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    assert tally["D"]["borda"] == tally["E"]["borda"] == 2
    assert tally["D"]["firsts"] == tally["E"]["firsts"] == 0
    assert tally["D"]["seconds"] > tally["E"]["seconds"]
    ranked = council.rank_candidate_ids(candidates, tally)
    assert ranked.index("D") < ranked.index("E")


def test_tiebreak_level_3_full_tie_broken_by_rank_score():
    # B and C are fully tied on borda/firsts/seconds/thirds; B's higher
    # rank_score (0.9 vs 0.1) breaks the tie.
    candidates = make_candidates([("A", 0.5), ("B", 0.9), ("C", 0.1)])
    round2 = [
        ballot_entry("c1", ["A", "B", "C"]),
        ballot_entry("c2", ["A", "C", "B"]),
        ballot_entry("c3", ["C", "B", "A"]),
        ballot_entry("c4", ["B", "C", "A"]),
    ]
    warnings = []
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    assert tally["B"] == tally["C"]
    ranked = council.rank_candidate_ids(candidates, tally)
    assert ranked.index("B") < ranked.index("C")


def test_tiebreak_level_4_rank_score_tie_broken_by_id():
    # D and G are fully tied on borda/firsts/seconds, and both have a
    # missing (default 0.0) rank_score -- lexicographic id breaks the tie.
    candidates = make_candidates(["D", "E", "F", "G"])
    round2 = [
        ballot_entry("x1", ["F", "D", "E"]),
        ballot_entry("x2", ["F", "G", "E"]),
    ]
    warnings = []
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    assert tally["D"] == tally["G"]
    ranked = council.rank_candidate_ids(candidates, tally)
    assert ranked.index("D") < ranked.index("G")
    assert "D" < "G"  # sanity: the tiebreak really is lexicographic ascending


def test_missing_rank_score_defaults_to_zero_point_zero():
    candidates = [{"id": "A"}, {"id": "B", "rank_score": None}, {"id": "C", "rank_score": "not-a-number"}]
    scores = council._rank_scores(candidates)
    assert scores == {"A": 0.0, "B": 0.0, "C": 0.0}


# --- 3. Invalid ballots: unknown ids, duplicates, wrong length ---------------
def test_ballot_with_unknown_id_has_it_stripped_and_a_warning_recorded():
    candidates = make_candidates(["A", "B", "C"])
    warnings = []
    cleaned = council.validate_ballot(["A", "B", "ZZZ"], ["A", "B", "C"], councilor="c1", warnings=warnings)
    # Only 2 valid ids remain after stripping ZZZ -- below BALLOT_LENGTH, so
    # the whole ballot is dropped (see validate_ballot's documented policy).
    assert cleaned is None
    assert any("unknown id" in w for w in warnings)
    assert any("dropped" in w for w in warnings)


def test_ballot_with_duplicate_ids_is_deduped_with_a_warning():
    warnings = []
    cleaned = council.validate_ballot(["A", "A", "B", "C"], ["A", "B", "C"], councilor="c1", warnings=warnings)
    assert cleaned == ["A", "B", "C"]
    assert any("duplicate" in w for w in warnings)


def test_ballot_too_short_after_validation_is_dropped_not_partially_scored():
    candidates = make_candidates(["A", "B", "C"])
    round2 = [ballot_entry("c1", ["A", "B"])]  # schema violation: only 2 ids
    warnings = []
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    assert tally["A"]["borda"] == 0
    assert tally["B"]["borda"] == 0
    assert any("dropped" in w for w in warnings)


def test_ballot_longer_than_three_is_truncated_with_a_warning():
    warnings = []
    cleaned = council.validate_ballot(["A", "B", "C", "D"], ["A", "B", "C", "D"], councilor="c1", warnings=warnings)
    assert cleaned == ["A", "B", "C"]
    assert any("truncated" in w for w in warnings)


def test_ballot_that_is_not_a_list_is_dropped_with_a_warning_not_a_crash():
    warnings = []
    cleaned = council.validate_ballot(None, ["A", "B", "C"], councilor="c1", warnings=warnings)
    assert cleaned is None
    assert any("dropped" in w for w in warnings)

    warnings2 = []
    cleaned2 = council.validate_ballot("A,B,C", ["A", "B", "C"], councilor="c1", warnings=warnings2)
    assert cleaned2 is None
    assert any("dropped" in w for w in warnings2)


def test_survives_a_council_json_with_every_kind_of_malformed_ballot_at_once():
    candidates = make_candidates(["A", "B", "C"])
    round2 = [
        ballot_entry("good", ["A", "B", "C"]),
        {"councilor": "dup", "ballot": ["A", "A", "B", "C"], "justification": "x"},
        {"councilor": "unknown_id", "ballot": ["A", "B", "ZZZ"], "justification": "x"},
        {"councilor": "too_short", "ballot": ["A"], "justification": "x"},
        {"councilor": "not_a_list", "ballot": "nope", "justification": "x"},
        {"councilor": "missing_ballot"},
        "not-even-an-object",
    ]
    warnings = []
    # Must not raise for any of the malformed shapes above.
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    assert tally["A"]["borda"] >= 3  # at least the "good" and "dup" (deduped) ballots scored
    assert len(warnings) >= 4


# --- 4. Abstention handling ---------------------------------------------------
def test_round2_entry_with_null_ballot_is_an_abstention_contributing_nothing():
    candidates = make_candidates(["A", "B", "C"])
    round2 = [
        ballot_entry("c1", ["A", "B", "C"]),
        {"councilor": "c2", "ballot": None, "justification": None},
    ]
    warnings = []
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    assert tally["A"] == {"borda": 3, "firsts": 1, "seconds": 0, "thirds": 0}
    assert any("c2" in w for w in warnings)


def test_empty_round2_produces_an_all_zero_tally_and_no_crash():
    candidates = make_candidates(["A", "B", "C"])
    tally = council.compute_tally(candidates, [], warnings=[])
    assert all(row == {"borda": 0, "firsts": 0, "seconds": 0, "thirds": 0} for row in tally.values())


def test_top3_justifications_only_come_from_councilors_whose_ballot_counted():
    candidates = make_candidates(["A", "B", "C"])
    round2 = [
        ballot_entry("c1", ["A", "B", "C"], "c1 likes A"),
        {"councilor": "c2", "ballot": None, "justification": "c2 would have said something"},
    ]
    warnings = []
    tally = council.compute_tally(candidates, round2, warnings=warnings)
    ranked = council.rank_candidate_ids(candidates, tally)
    top3 = council.build_top3(candidates, round2, tally, ranked)
    a_entry = next(e for e in top3 if e["id"] == "A")
    assert a_entry["justifications"] == {"c1": "c1 likes A"}
    assert "c2" not in a_entry["justifications"]


# --- 5. CLI round-trip ---------------------------------------------------------
def _write_council_json(run_dir, data):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "council.json").write_text(json.dumps(data))


def test_cli_tally_round_trip_on_tmp_path(tmp_path, capsys):
    run_dir = tmp_path / "run-1"
    data = {
        "candidates": make_candidates(["A", "B", "C"]),
        "round1": [],
        "round2": [ballot_entry("c1", ["A", "B", "C"])],
    }
    _write_council_json(run_dir, data)

    exit_code = council.main(["tally", "--run-dir", str(run_dir)])
    assert exit_code == 0

    out = json.loads(capsys.readouterr().out)
    assert out["tally"]["A"]["borda"] == 3

    written = json.loads((run_dir / "council.json").read_text())
    assert written["tally"]["A"]["borda"] == 3
    assert written["top3"][0]["id"] == "A"
    assert written["method"] == {"points": [3, 2, 1], "tiebreak": ["borda", "firsts", "seconds", "rank_score", "id"]}
    # Original candidates/round1/round2 must survive the round trip unchanged.
    assert written["candidates"] == data["candidates"]
    assert written["round2"] == data["round2"]


def test_cli_tally_preserves_pre_existing_warnings():
    data = {
        "candidates": make_candidates(["A", "B", "C"]),
        "round1": [],
        "round2": [ballot_entry("c1", ["A", "B", "C"])],
        "warnings": ["council skipped on a prior stage for some reason"],
    }
    result = council.tally_council(data)
    assert "council skipped on a prior stage for some reason" in result["warnings"]


def test_tally_run_with_no_candidates_does_not_crash():
    data = {"candidates": [], "round1": [], "round2": []}
    result = council.tally_council(data)
    assert result["tally"] == {}
    assert result["top3"] == []
    assert any("no candidates" in w for w in result["warnings"])


# --- 6. Byte-determinism -------------------------------------------------------
def test_byte_determinism_across_two_runs(tmp_path):
    data = {
        "candidates": make_candidates([("A", 0.5), ("B", 0.9), ("C", 0.1)]),
        "round1": [{"councilor": "c1", "nominations": [{"id": "A", "argument": "novel"}]}],
        "round2": [
            ballot_entry("c1", ["A", "B", "C"], "j1"),
            ballot_entry("c2", ["B", "A", "C"], "j2"),
        ],
    }

    run_a = tmp_path / "run-a"
    run_b = tmp_path / "run-b"
    _write_council_json(run_a, data)
    _write_council_json(run_b, data)

    council.main(["tally", "--run-dir", str(run_a)])
    council.main(["tally", "--run-dir", str(run_b)])

    bytes_a = (run_a / "council.json").read_bytes()
    bytes_b = (run_b / "council.json").read_bytes()
    assert bytes_a == bytes_b

    # Running tally a second time over its own already-tallied output is
    # also stable (idempotent), not just consistent across fresh copies.
    council.main(["tally", "--run-dir", str(run_a)])
    bytes_a_again = (run_a / "council.json").read_bytes()
    assert bytes_a == bytes_a_again
