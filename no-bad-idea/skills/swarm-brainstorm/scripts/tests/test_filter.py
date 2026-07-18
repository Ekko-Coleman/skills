"""Tests for the Stage 4 filter engine.

These verify *algorithmic correctness on synthetic data* only — per U2's
Verification note, they do NOT establish real-swarm separability (that is U10's
held-out real-data checkpoint). The fixtures deliberately assume the very
separability the experiment is testing for.

The nine scenarios below map 1:1 to the plan doc's U2 test scenarios.
"""

import json

import numpy as np
import pytest

import filter as filt


# --- Fixture helpers -------------------------------------------------------
def make_ideas(items):
    """items: list of str or (text, persona_id, constraint_id) tuples."""
    ideas = []
    for i, item in enumerate(items):
        if isinstance(item, tuple):
            text, persona_id, constraint_id = item
        else:
            text, persona_id, constraint_id = item, f"p{i}", f"c{i}"
        ideas.append(filt.Idea(text=text, persona_id=persona_id, constraint_id=constraint_id))
    return ideas


# Three dense, lexically-distinct themes.
def theme_solar(n):
    places = [
        "villages", "towns", "farms", "schools", "clinics", "markets",
        "temples", "harbors", "orchards", "vineyards", "deserts", "islands",
    ]
    return [
        f"Install a solar powered water pump to serve remote {places[i % len(places)]}."
        for i in range(n)
    ]


def theme_compost(n):
    spots = [
        "apartment blocks", "office towers", "school canteens", "night markets",
        "train stations", "hospital wards", "hotel kitchens", "food courts",
        "sports arenas", "college dorms", "shopping malls", "bus depots",
    ]
    return [
        f"Place shared compost bins for kitchen waste inside urban {spots[i % len(spots)]}."
        for i in range(n)
    ]


def theme_bicycle(n):
    uses = [
        "phone chargers", "street lamps", "water heaters", "radio sets",
        "laptop banks", "grain mills", "fan units", "well pumps",
        "sewing machines", "tool sheds", "night stalls", "clinic fridges",
    ]
    return [
        f"Build pedal powered bicycle generators to run village {uses[i % len(uses)]}."
        for i in range(n)
    ]


WEIRD_ONE_OFFS = [
    "A museum where visitors trade personal secrets for their admission tickets.",
    "Teach clever crows to gather litter in exchange for shiny colored tokens.",
    "Compose a slow symphony that only ever plays when the ocean tide comes in.",
    "Issue a local currency backed entirely by promises to plant native forests.",
    "Design walking shoes that quietly record the wearer's footsteps as jazz music.",
]


# --- Scenario 1: happy path ------------------------------------------------
def test_happy_path_three_baselines_five_outliers():
    ideas = make_ideas(
        theme_solar(32) + theme_compost(32) + theme_bicycle(31) + WEIRD_ONE_OFFS
    )
    assert len(ideas) == 100

    result = filt.filter_ideas(ideas)

    assert result.baseline["status"] == "ok"
    assert result.baseline["cluster_count"] == 3, result.baseline
    # Each theme's total mass is well above the consensus floor.
    assert all(c["count"] >= 3 for c in result.baseline["clusters"])

    assert result.outliers["status"] == "ok"
    outlier_texts = {o["text"] for o in result.outliers["outliers"]}
    for one_off in WEIRD_ONE_OFFS:
        assert one_off in outlier_texts, f"missing one-off: {one_off}"


# --- Scenario 2: dedup ------------------------------------------------------
def test_dedup_paraphrases_collapse_and_do_not_inflate_count():
    paraphrases = [
        "Install solar panels on every school rooftop in the district.",
        "Install solar panels on all school rooftops in the district.",
        "Install solar panels on every school roof in the district.",
        "Install solar panels on each school rooftop in the district.",
        "Install solar panels on every school building rooftop in the district.",
    ]
    fillers = [
        "Convert abandoned phone booths into free lending libraries.",
        "Convert abandoned phone booths into small lending libraries.",
    ]
    ideas = make_ideas(paraphrases + fillers)
    result = filt.filter_ideas(ideas)

    # The 5 near-identical paraphrases collapse to a single representative.
    assert result.baseline["duplicates_collapsed"] >= len(paraphrases) - 1
    assert result.baseline["survivors"] <= len(ideas) - (len(paraphrases) - 1)

    # No single paraphrase wording shows up as multiple distinct outliers.
    outlier_texts = [o["text"] for o in result.outliers["outliers"]]
    para_hits = [t for t in outlier_texts if t in paraphrases]
    assert len(para_hits) <= 1


# --- Scenario 3: typo / gibberish suppression ------------------------------
def test_typos_and_gibberish_gated_but_orthogonal_idea_surfaced():
    keyboard_mash = "asdfgh qwerty zxcvbn plkmnj wqxzj"
    misspelled = "Buildng a birdge usign recyled plasstic bottlez adn cablez."
    well_formed_orthogonal = (
        "The mayor could pay residents to walk their elderly neighbors to work."
    )
    ideas = make_ideas(
        theme_solar(6)
        + [keyboard_mash, misspelled, well_formed_orthogonal]
    )
    result = filt.filter_ideas(ideas)

    outlier_texts = {o["text"] for o in result.outliers["outliers"]}
    assert keyboard_mash not in outlier_texts
    assert misspelled not in outlier_texts
    assert well_formed_orthogonal in outlier_texts
    assert result.outliers["gated_out"] >= 2


# --- Scenario 4: top-N cap -------------------------------------------------
def test_top_n_cap_returns_exactly_n_in_descending_order():
    isolated = [
        "A museum where visitors trade personal secrets for admission tickets.",
        "Teach clever crows to gather litter for shiny colored tokens.",
        "Compose a symphony that only plays when the ocean tide comes in.",
        "Issue a currency backed entirely by promises to plant native forests.",
        "Design shoes that quietly record the wearer footsteps as jazz music.",
        "Paint rooftops with maps of the stars for passing airplane pilots.",
    ]
    ideas = make_ideas(isolated)
    result = filt.filter_ideas(ideas, top_n=3, consensus_min_count=3)

    assert result.outliers["count"] == 3
    # More qualifying outliers than the cap, so all were considered.
    assert result.outliers["candidates_considered"] == len(isolated)
    scores = [o["rank_score"] for o in result.outliers["outliers"]]
    assert scores == sorted(scores, reverse=True)


# --- Scenario 5: blob (empty outliers sentinel) ----------------------------
def test_blob_yields_empty_outliers_sentinel():
    ideas = make_ideas(theme_solar(12))
    result = filt.filter_ideas(ideas)

    assert result.outliers["status"] == "no_outliers"
    assert result.outliers["outliers"] == []
    # A blob still forms a (single) consensus baseline — distinct from the
    # degenerate-baseline case.
    assert result.baseline["status"] == "ok"
    assert result.baseline["cluster_count"] == 1


# --- Scenario 6: degenerate baseline ---------------------------------------
def test_degenerate_baseline_marker_distinct_from_blob():
    # Two identical well-formed ideas: collapse to one representative of
    # weight 2, which is below the consensus floor (3) -> no consensus cluster,
    # but the survivor is a legitimate lone outlier.
    ideas = make_ideas(
        [
            "Convert unused rooftop space into shared community vegetable gardens.",
            "Convert unused rooftop space into shared community vegetable gardens.",
        ]
    )
    result = filt.filter_ideas(ideas, consensus_min_count=3)

    assert result.baseline["status"] == "no_consensus"
    assert result.baseline["clusters"] == []
    assert result.outliers["status"] == "ok"
    assert result.outliers["count"] == 1


# --- Scenario 7: edge cases -------------------------------------------------
def _assert_wellformed(result):
    for payload, required in (
        (result.baseline, ("status", "clusters", "cluster_count", "total_ideas")),
        (result.outliers, ("status", "outliers", "count", "top_n")),
    ):
        for key in required:
            assert key in payload
        # Must be JSON serializable.
        json.dumps(payload)


def test_edge_empty_input():
    result = filt.filter_ideas(make_ideas([]))
    _assert_wellformed(result)
    assert result.baseline["status"] == "no_consensus"
    assert result.outliers["status"] == "no_outliers"


def test_edge_single_idea():
    result = filt.filter_ideas(make_ideas(["A single lonely well formed brainstorm idea."]))
    _assert_wellformed(result)
    # One idea cannot form consensus; it is a lone outlier.
    assert result.baseline["status"] == "no_consensus"
    assert result.outliers["count"] == 1


def test_edge_all_identical():
    result = filt.filter_ideas(make_ideas(["Reduce plastic waste with reusable containers."] * 5))
    _assert_wellformed(result)
    # All-identical is maximum consensus (a blob), not novelty.
    assert result.baseline["status"] == "ok"
    assert result.baseline["cluster_count"] == 1
    assert result.baseline["clusters"][0]["count"] == 5
    assert result.outliers["status"] == "no_outliers"


def test_edge_fewer_than_two_survivors():
    # Distinct texts that all collapse to one representative.
    result = filt.filter_ideas(
        make_ideas(["Grow food on the walls.", "Grow food on the walls!"])
    )
    _assert_wellformed(result)


def test_edge_non_ascii_and_punctuation_only():
    result = filt.filter_ideas(
        make_ideas(["¡¿ — … !!! ??? ***", "你好 世界 こんにちは مرحبا", "。、！？"])
    )
    _assert_wellformed(result)
    # Punctuation-only / non-latin content is gated (no latin word tokens),
    # so it cannot surface as an outlier, but nothing crashes.
    assert result.outliers["status"] == "no_outliers"


# --- Scenario 8: provenance -------------------------------------------------
def test_provenance_preserved_on_outliers():
    ideas = make_ideas(
        [
            ("A museum where visitors trade personal secrets for tickets.", "jester-7", "no-buzzwords"),
            ("Teach clever crows to gather litter for shiny colored tokens.", "alien-3", "budget-zero"),
        ]
        + list(theme_solar(5))
    )
    result = filt.filter_ideas(ideas)
    by_text = {o["text"]: o for o in result.outliers["outliers"]}

    assert by_text["A museum where visitors trade personal secrets for tickets."]["persona_id"] == "jester-7"
    assert by_text["A museum where visitors trade personal secrets for tickets."]["constraint_id"] == "no-buzzwords"
    assert by_text["Teach clever crows to gather litter for shiny colored tokens."]["persona_id"] == "alien-3"
    assert by_text["Teach clever crows to gather litter for shiny colored tokens."]["constraint_id"] == "budget-zero"


# --- Scenario 9: fallback embeddings flag ----------------------------------
def test_fallback_embeddings_runs_and_matches_schema(monkeypatch):
    def fake_embed(texts):
        vecs = []
        for t in texts:
            low = t.lower()
            if "solar" in low:
                vecs.append([1.0, 0.0, 0.0])
            elif "jazz" in low:
                vecs.append([0.0, 1.0, 0.0])
            else:
                vecs.append([0.0, 0.0, 1.0])
        return np.asarray(vecs, dtype=float)

    # Replace the real (heavy, optional) embedding path with a deterministic
    # stub so the flag is exercised end-to-end with no model download.
    monkeypatch.setattr(filt, "_embed", fake_embed)

    ideas = make_ideas(
        [
            "Deploy a solar powered water pump in the north village.",
            "Deploy a solar powered water pump in the south village.",
            "Deploy a solar powered water pump in the east village.",
            "Compose a symphony performed entirely in improvised jazz.",
            "Knit a bridge across the river from recycled wool.",
        ]
    )
    result = filt.filter_ideas(ideas, use_embeddings=True)

    _assert_wellformed(result)
    assert result.baseline["status"] in {"ok", "no_consensus"}
    assert result.outliers["status"] in {"ok", "no_outliers"}


# --- HDBSCAN alternate clustering mode -------------------------------------
def test_hdbscan_mode_runs_end_to_end():
    ideas = make_ideas(theme_solar(10) + theme_compost(10) + WEIRD_ONE_OFFS)
    result = filt.filter_ideas(ideas, cluster_mode="hdbscan")
    _assert_wellformed(result)
    assert result.baseline["cluster_count"] >= 1


# --- CLI / disk round-trip -------------------------------------------------
def test_cli_writes_schema_valid_files(tmp_path):
    run_dir = tmp_path / "run-test"
    run_dir.mkdir()
    ideas_payload = {
        "ideas": [
            {"text": t, "persona_id": f"p{i}", "constraint_id": f"c{i}"}
            for i, t in enumerate(theme_solar(6) + WEIRD_ONE_OFFS)
        ],
        "scheduled": 11,
        "returned": 11,
    }
    (run_dir / "ideas.json").write_text(json.dumps(ideas_payload))

    rc = filt.main(["--run-dir", str(run_dir)])
    assert rc == 0

    baseline = json.loads((run_dir / "baseline.json").read_text())
    outliers = json.loads((run_dir / "outliers.json").read_text())
    assert baseline["status"] in {"ok", "no_consensus"}
    assert outliers["status"] in {"ok", "no_outliers"}
    # Provenance preserved through the disk round-trip.
    if outliers["outliers"]:
        assert "persona_id" in outliers["outliers"][0]
        assert "constraint_id" in outliers["outliers"][0]


# --- Model provenance & filter_detail.json ---------------------------------
def test_load_ideas_reads_model_key(tmp_path):
    path = tmp_path / "ideas.json"
    path.write_text(
        json.dumps(
            {
                "ideas": [
                    {"text": "An idea with a model.", "model": "opus"},
                    {"text": "An idea without a model."},
                ]
            }
        )
    )
    ideas = filt.load_ideas(path)
    assert ideas[0].model == "opus"
    assert ideas[1].model is None


def test_model_flows_load_to_dedup_group_models_and_weight():
    # Three near-duplicate paraphrases (from the dedup scenario above),
    # sourced from two different models.
    ideas = [
        filt.Idea(text="Install solar panels on every school rooftop in the district.", model="haiku"),
        filt.Idea(text="Install solar panels on all school rooftops in the district.", model="haiku"),
        filt.Idea(text="Install solar panels on every school roof in the district.", model="sonnet"),
    ]
    similarity = filt.similarity_for([i.text for i in ideas], use_embeddings=False)
    survivors = filt.collapse_duplicates(ideas, similarity, filt.DEFAULT_DEDUP_THRESHOLD)

    assert len(survivors) == 1
    survivor = survivors[0]
    assert survivor.weight == 3
    assert survivor.weight == len(survivor.member_indices)
    assert filt._model_counts(ideas, survivor.member_indices) == {"haiku": 2, "sonnet": 1}


def test_consensus_cluster_models_aggregation():
    # All-identical text -> single survivor, single consensus cluster; models
    # aggregate over the raw ideas the survivor collapsed.
    text = "Reduce plastic waste with reusable containers."
    models = ["haiku", "haiku", "sonnet", "opus", "haiku"]
    ideas = [
        filt.Idea(text=text, persona_id=f"p{i}", constraint_id=f"c{i}", model=m)
        for i, m in enumerate(models)
    ]
    result = filt.filter_ideas(ideas)

    assert result.baseline["status"] == "ok"
    assert result.baseline["cluster_count"] == 1
    cluster = result.baseline["clusters"][0]
    assert cluster["count"] == 5
    assert cluster["models"] == {"haiku": 3, "sonnet": 1, "opus": 1}


def test_missing_model_defaults_to_unknown():
    # No `model` set anywhere -> every provenance field/dict falls back to
    # "unknown", both on the consensus cluster and on an outlier.
    ideas = make_ideas(
        ["Reduce plastic waste with reusable containers."] * 3
        + list(theme_solar(5))
        + [WEIRD_ONE_OFFS[0]]
    )
    result = filt.filter_ideas(ideas)

    consensus_cluster = next(c for c in result.baseline["clusters"] if c["count"] >= 3)
    assert consensus_cluster["models"] == {"unknown": consensus_cluster["count"]}

    outlier = next(o for o in result.outliers["outliers"] if o["text"] == WEIRD_ONE_OFFS[0])
    assert outlier["model"] == "unknown"
    assert outlier["models"] == {"unknown": 1}
    assert outlier["agent_count"] == 1


def test_filter_detail_row_count_matches_raw_ideas():
    ideas = make_ideas(theme_solar(6) + theme_compost(6) + WEIRD_ONE_OFFS)
    result = filt.filter_ideas(ideas)

    assert len(result.detail) == len(ideas)
    assert [row["index"] for row in result.detail] == list(range(len(ideas)))
    _assert_wellformed(result)


def test_filter_detail_dispositions_partition():
    ideas = make_ideas(theme_solar(6) + theme_compost(6) + WEIRD_ONE_OFFS)
    result = filt.filter_ideas(ideas)

    valid = {"consensus", "outlier", "gated", "isolated_below_topn", "duplicate"}
    for row in result.detail:
        assert row["disposition"] in valid, row

    by_index = {row["index"]: row for row in result.detail}
    for row in result.detail:
        if row["disposition"] == "duplicate":
            assert row["duplicate_of"] is not None
            rep = by_index[row["duplicate_of"]]
            assert rep["disposition"] != "duplicate"
            # Duplicates inherit null scores.
            assert row["isolation"] is None
            assert row["surprisal"] is None
            assert row["rank_score"] is None
        else:
            assert row["duplicate_of"] is None

    # The two dense baseline themes each produce a consensus representative row.
    consensus_rows = [r for r in result.detail if r["disposition"] == "consensus"]
    assert len(consensus_rows) >= 2
    for row in consensus_rows:
        assert row["cluster_id"] is not None
        assert row["isolation"] is None  # only ranked survivors carry scores
        assert row["surprisal"] is None
        assert row["rank_score"] is None

    outlier_rows = [r for r in result.detail if r["disposition"] == "outlier"]
    assert outlier_rows
    for row in outlier_rows:
        assert row["cluster_id"] is None
        assert row["isolation"] is not None
        assert row["rank_score"] is not None


def test_filter_detail_isolated_below_topn():
    isolated = [
        "A museum where visitors trade personal secrets for admission tickets.",
        "Teach clever crows to gather litter for shiny colored tokens.",
        "Compose a symphony that only plays when the ocean tide comes in.",
        "Issue a currency backed entirely by promises to plant native forests.",
        "Design shoes that quietly record the wearer footsteps as jazz music.",
        "Paint rooftops with maps of the stars for passing airplane pilots.",
    ]
    ideas = make_ideas(isolated)
    result = filt.filter_ideas(ideas, top_n=3, consensus_min_count=3)

    dispositions = {row["disposition"] for row in result.detail}
    assert "outlier" in dispositions
    assert "isolated_below_topn" in dispositions

    below = [r for r in result.detail if r["disposition"] == "isolated_below_topn"]
    for row in below:
        assert row["isolation"] is not None
        assert row["rank_score"] is not None
        assert row["cluster_id"] is None


def test_filter_detail_deterministic_json():
    ideas = make_ideas(theme_solar(6) + theme_compost(6) + WEIRD_ONE_OFFS)
    result_a = filt.filter_ideas(ideas)
    result_b = filt.filter_ideas(ideas)

    json_a = json.dumps({"rows": result_a.detail}, indent=2, ensure_ascii=False)
    json_b = json.dumps({"rows": result_b.detail}, indent=2, ensure_ascii=False)
    assert json_a == json_b


def test_cli_writes_filter_detail_json(tmp_path):
    run_dir = tmp_path / "run-test"
    run_dir.mkdir()
    items = theme_solar(6) + WEIRD_ONE_OFFS
    ideas_payload = {
        "ideas": [
            {
                "text": t,
                "persona_id": f"p{i}",
                "constraint_id": f"c{i}",
                "model": "haiku" if i % 2 == 0 else "sonnet",
            }
            for i, t in enumerate(items)
        ],
        "scheduled": len(items),
        "returned": len(items),
    }
    (run_dir / "ideas.json").write_text(json.dumps(ideas_payload))

    rc = filt.main(["--run-dir", str(run_dir)])
    assert rc == 0

    detail = json.loads((run_dir / "filter_detail.json").read_text())
    assert "rows" in detail
    assert len(detail["rows"]) == len(items)
    for row in detail["rows"]:
        assert row["model"] in {"haiku", "sonnet"}


def test_cli_detail_path_override(tmp_path):
    run_dir = tmp_path / "run-test"
    run_dir.mkdir()
    items = theme_solar(6) + WEIRD_ONE_OFFS
    ideas_payload = {
        "ideas": [{"text": t} for t in items],
        "scheduled": len(items),
        "returned": len(items),
    }
    (run_dir / "ideas.json").write_text(json.dumps(ideas_payload))
    custom_detail = tmp_path / "custom_detail.json"

    rc = filt.main(["--run-dir", str(run_dir), "--detail", str(custom_detail)])
    assert rc == 0
    assert custom_detail.exists()
    assert not (run_dir / "filter_detail.json").exists()
