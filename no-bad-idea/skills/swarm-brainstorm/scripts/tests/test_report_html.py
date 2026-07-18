"""Tests for the Stage 6 self-contained HTML run-report generator.

Two run-dir fixtures:

- a synthetic *full-featured* run dir with every file, including the newer
  ``filter_detail.json`` and ``council.json``;
- a synthetic *legacy* run dir with only the original files and no
  ``model``/``by_model``/``filter_detail``/``council`` fields at all.

Both must build without crashing; the legacy one must render visible
fallback notes rather than silently omitting sections.
"""

import json

import report_html as rh


# --- Fixture builders --------------------------------------------------------
def write_full_featured_run(run_dir):
    (run_dir / "seeds.json").write_text(json.dumps([
        {
            "id": "p01",
            "persona": "You are a ruthless steel magnate who thinks only in tonnage.",
            "constraints": ["Answer in 2 sentences or fewer."],
            "problem_slice": "Get the machine moving again.",
            "temperature": 0.85,
            "model": "haiku",
        },
        {
            "id": "p02",
            "persona": "You are a logistics officer who judges by mass and energy cost.",
            "constraints": ["Answer in 14 words or fewer."],
            "problem_slice": "Route stored energy to crank the engine.",
            "temperature": 1.0,
            "model": "sonnet",
        },
        {
            "id": "p03",
            "persona": "You are a five year old with a cardboard box.",
            "constraints": ["Answer must be phrased as a recipe."],
            "problem_slice": "The car is asleep and won't wake up.",
            "temperature": 1.1,
            "model": "opus",
        },
    ]))

    (run_dir / "ideas.json").write_text(json.dumps({
        "ideas": [
            {"text": "Push the machine to build momentum.", "persona_id": "p01", "constraint_id": "p01", "model": "haiku"},
            {"text": "Jumper cables, shortest path, minimize resistance.", "persona_id": "p02", "constraint_id": "p02", "model": "sonnet"},
            {"text": "<script>alert(1)</script> tape wires and hope.", "persona_id": "p03", "constraint_id": "p03", "model": "opus"},
        ],
        "scheduled": 3,
        "returned": 3,
        "by_model": {
            "haiku": {"scheduled": 1, "returned": 1},
            "sonnet": {"scheduled": 1, "returned": 1},
            "opus": {"scheduled": 1, "returned": 1},
        },
    }))

    (run_dir / "baseline.json").write_text(json.dumps({
        "status": "ok",
        "clusters": [
            {
                "cluster_id": 0,
                "count": 2,
                "member_count": 2,
                "representative_text": "Push the machine to build momentum.",
                "example_texts": ["Push the machine to build momentum.", "Rock the car free."],
                "models": {"haiku": 2},
            }
        ],
        "cluster_count": 1,
    }))

    (run_dir / "outliers.json").write_text(json.dumps({
        "status": "ok",
        "outliers": [
            {
                "text": "<script>alert(1)</script> tape wires and hope.",
                "persona_id": "p03",
                "constraint_id": "p03",
                "isolation": 0.9,
                "surprisal": 3.2,
                "rank_score": 1.0,
                "model": "opus",
                "models": {"opus": 1},
                "agent_count": 1,
            }
        ],
        "count": 1,
        "top_n": 30,
        "candidates_considered": 1,
        "gated_out": 0,
    }))

    (run_dir / "ledger.json").write_text(json.dumps({
        "count": 9,
        "spends": [
            {"stage": "calibration", "n": 3, "count_after": 3},
            {"stage": "swarm", "n": 3, "count_after": 6},
            {"stage": "council", "n": 6 - 3, "count_after": 9},
        ],
    }))

    (run_dir / "calibration.json").write_text(json.dumps({
        "constraint_level": 0,
        "temperature": "per-seed base",
        "best_score": 0.91,
        "cleared": True,
        "floor": 0.4,
        "batch_size": 3,
        "batch_seed_ids": ["p01", "p02", "p03"],
        "note": "Test fixture calibration.",
    }))

    (run_dir / "filter_detail.json").write_text(json.dumps([
        {
            "index": 0, "text": "Push the machine to build momentum.",
            "persona_id": "p01", "constraint_id": "p01", "model": "haiku",
            "survivor_index": 0, "duplicate_of": None, "cluster_id": 0,
            "disposition": "consensus", "isolation": 0.2, "surprisal": 1.1, "rank_score": 0.3,
        },
        {
            "index": 1, "text": "Jumper cables, shortest path, minimize resistance.",
            "persona_id": "p02", "constraint_id": "p02", "model": "sonnet",
            "survivor_index": 1, "duplicate_of": None, "cluster_id": None,
            "disposition": "gated", "isolation": 0.4, "surprisal": 1.6, "rank_score": 0.5,
        },
        {
            "index": 2, "text": "<script>alert(1)</script> tape wires and hope.",
            "persona_id": "p03", "constraint_id": "p03", "model": "opus",
            "survivor_index": 2, "duplicate_of": None, "cluster_id": None,
            "disposition": "outlier", "isolation": 0.9, "surprisal": 3.2, "rank_score": 1.0,
        },
    ]))

    (run_dir / "council.json").write_text(json.dumps({
        "candidates": [
            {"id": "B0", "text": "Push the machine to build momentum."},
            {"id": "O1", "text": "<script>alert(1)</script> tape wires and hope."},
        ],
        "round1": [
            {"councilor": "councilor-1", "top3": ["O1", "B0"], "arguments": {"O1": "Genuinely novel reframe.", "B0": "Safe fallback."}},
            {"councilor": "councilor-2", "top3": ["O1"], "arguments": {"O1": "Feasible and surprising."}},
        ],
        "round2": [
            {"councilor": "councilor-1", "ballot": ["O1", "B0"], "justification": "O1 stands out."},
        ],
        "tally": {"O1": 5, "B0": 2},
        "top3": [
            {"id": "O1", "rank": 1, "borda": 5, "title": "Tape-and-hope reframe", "justifications": {"councilor-1": "Novel.", "councilor-2": "Feasible."}},
            {"id": "B0", "rank": 2, "borda": 2, "justifications": {"councilor-1": "Safe fallback."}},
        ],
        "method": "borda-3/2/1",
        "warnings": [],
    }))

    (run_dir / "report.md").write_text(
        "# Swarm Brainstorm Report — A dead car battery in a parking garage\n\nBody text.\n"
    )


def write_legacy_run(run_dir):
    """Predates model provenance, by_model, filter_detail.json, council.json."""
    (run_dir / "seeds.json").write_text(json.dumps([
        {
            "id": "p01",
            "persona": "You are a ruthless steel magnate.",
            "constraints": ["Answer in 2 sentences or fewer."],
            "problem_slice": "Get the machine moving again.",
            "temperature": 0.85,
        },
    ]))
    (run_dir / "ideas.json").write_text(json.dumps({
        "ideas": [{"text": "Push the machine.", "persona_id": "p01", "constraint_id": "p01"}],
        "scheduled": 1,
        "returned": 1,
    }))
    (run_dir / "baseline.json").write_text(json.dumps({
        "status": "no_consensus",
        "clusters": [],
        "cluster_count": 0,
    }))
    (run_dir / "outliers.json").write_text(json.dumps({
        "status": "ok",
        "outliers": [
            {"text": "Push the machine.", "persona_id": "p01", "constraint_id": "p01", "isolation": 0.5, "surprisal": 1.0, "rank_score": 1.0}
        ],
        "count": 1,
        "top_n": 30,
        "candidates_considered": 1,
        "gated_out": 0,
    }))
    (run_dir / "ledger.json").write_text(json.dumps({"count": 1, "spends": [{"stage": "swarm", "n": 1, "count_after": 1}]}))
    (run_dir / "calibration.json").write_text(json.dumps({
        "constraint_level": 0, "best_score": 0.8, "cleared": True, "floor": 0.4,
    }))
    (run_dir / "report.md").write_text("# Swarm Brainstorm Report — Legacy problem statement\n\nBody.\n")


# --- Tests --------------------------------------------------------------------
def test_full_featured_run_builds_with_svg_and_grid(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_full_featured_run(run_dir)

    out = rh.cmd_build(run_dir, None)
    text = out.read_text(encoding="utf-8")

    assert "<svg" in text
    assert "3 row(s)." in text  # grid row count matches filter_detail.json's 3 rows
    for color in rh.MODEL_COLORS.values():
        assert color in text  # every model's fixed color appears somewhere


def test_legacy_run_builds_with_fallback_notes(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_legacy_run(run_dir)

    out = rh.cmd_build(run_dir, None)
    text = out.read_text(encoding="utf-8")

    assert "not produced this run" in text or "not available" in text
    # Legacy run has no filter_detail.json -> grid falls back to ideas.json.
    assert "1 row(s)." in text
    assert "blank filter columns" in text


def test_no_external_urls(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_full_featured_run(run_dir)

    out = rh.cmd_build(run_dir, None)
    text = out.read_text(encoding="utf-8")

    assert "http://" not in text
    assert "https://" not in text
    assert "<script src" not in text
    assert not ("<link" in text and "href" in text)


def test_hostile_idea_text_is_escaped(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_full_featured_run(run_dir)

    out = rh.cmd_build(run_dir, None)
    text = out.read_text(encoding="utf-8")

    assert "<script>alert(1)</script>" not in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text


def test_byte_identical_across_two_builds(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_full_featured_run(run_dir)

    out1 = rh.cmd_build(run_dir, tmp_path / "one.html")
    out2 = rh.cmd_build(run_dir, tmp_path / "two.html")

    assert out1.read_bytes() == out2.read_bytes()


def test_out_override_respected(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_legacy_run(run_dir)

    custom_out = tmp_path / "custom" / "somewhere.html"
    custom_out.parent.mkdir(parents=True)
    result_path = rh.cmd_build(run_dir, custom_out)

    assert result_path == custom_out
    assert custom_out.exists()
    assert not (run_dir / "report.html").exists()


def test_default_out_path_is_run_dir_report_html(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_legacy_run(run_dir)

    result_path = rh.cmd_build(run_dir, None)

    assert result_path == run_dir / "report.html"
    assert result_path.exists()


def test_council_missing_reports_not_run(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_legacy_run(run_dir)

    out = rh.cmd_build(run_dir, None)
    text = out.read_text(encoding="utf-8")

    assert "Council was not run this run" in text


def test_council_top3_rendered(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    write_full_featured_run(run_dir)

    out = rh.cmd_build(run_dir, None)
    text = out.read_text(encoding="utf-8")

    assert "Borda 5" in text
    assert "Round 1 nominations" in text


def test_selftest_passes():
    assert rh.run_selftest() == 0
