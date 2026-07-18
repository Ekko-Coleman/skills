"""Tests for eval/judge.py — all LLM calls mocked via injected call_fn (R24)."""

import judge


def test_default_call_fn_raises_without_backend():
    # The real backend must never be reachable in a default/tested path.
    try:
        judge.run_judge("problem", "solution")
    except RuntimeError as exc:
        assert "no real LLM backend" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected RuntimeError from unwired default backend")


def test_run_judge_passthrough_float_shape():
    def call_fn(**_kwargs):
        return {"feasibility": 0.9, "effectiveness": 0.5, "realism": 0.25}

    result = judge.run_judge("p", "s", call_fn=call_fn)
    assert result["feasibility"] == 0.9
    assert result["effectiveness"] == 0.5
    assert result["realism"] == 0.25
    assert result["raw"] == {"feasibility": 0.9, "effectiveness": 0.5, "realism": 0.25}
    assert set(result["criteria"]) == {"feasibility", "effectiveness", "realism"}


def test_run_judge_kit_verdict_shape_reduction():
    # Real kit shape: 1 fulfils -> conf; 0 does-not -> 1-conf; -1 parse-fail -> 0.5
    def call_fn(**_kwargs):
        return {
            "feasibility": 1, "feasibilityconf": 0.8,
            "effectiveness": 0, "effectivenessconf": 0.6,
            "realism": -1, "realismconf": 0.3,
        }

    result = judge.run_judge("p", "s", call_fn=call_fn)
    assert result["feasibility"] == 0.8
    assert abs(result["effectiveness"] - 0.4) < 1e-9
    assert result["realism"] == 0.5


def test_run_judge_bool_not_mistaken_for_verdict_int():
    # bool is an int subclass — must be treated as pass/fail, not -1/0/1.
    def call_fn(**_kwargs):
        return {"feasibility": True, "effectiveness": False, "realism": True}

    result = judge.run_judge("p", "s", call_fn=call_fn)
    assert result["feasibility"] == 1.0
    assert result["effectiveness"] == 0.0
    assert result["realism"] == 1.0


def test_run_judge_missing_criterion_defaults_zero():
    def call_fn(**_kwargs):
        return {"feasibility": 1.0}

    result = judge.run_judge("p", "s", call_fn=call_fn)
    assert result["feasibility"] == 1.0
    assert result["effectiveness"] == 0.0
    assert result["realism"] == 0.0


def test_run_judge_forwards_all_kwargs_to_call_fn():
    captured = {}

    def call_fn(**kwargs):
        captured.update(kwargs)
        return {"feasibility": 1.0, "effectiveness": 1.0, "realism": 1.0}

    judge.run_judge("the-problem", "the-solution", call_fn=call_fn,
                    num_rounds=3, confidence_threshold=0.5, retrieval_k=7)
    assert captured["problem"] == "the-problem"
    assert captured["solution"] == "the-solution"
    assert captured["num_rounds"] == 3
    assert captured["confidence_threshold"] == 0.5
    assert captured["retrieval_k"] == 7
    assert set(captured["criteria_definitions"]) == {"feasibility", "effectiveness", "realism"}


def test_judge_outliers_means_and_provenance():
    def call_fn(*, solution, **_kwargs):
        # Deterministic per-solution scores so the mean is checkable.
        table = {
            "idea-a": {"feasibility": 1.0, "effectiveness": 0.0, "realism": 0.5},
            "idea-b": {"feasibility": 0.0, "effectiveness": 1.0, "realism": 0.5},
        }
        return table[solution]

    outliers = [
        {"text": "idea-a", "persona_id": "p1", "constraint_id": "c1"},
        {"text": "idea-b", "persona_id": "p2", "constraint_id": "c2"},
    ]
    result = judge.judge_outliers("problem", outliers, call_fn=call_fn)

    assert result["count"] == 2
    assert result["mean"]["feasibility"] == 0.5
    assert result["mean"]["effectiveness"] == 0.5
    assert result["mean"]["realism"] == 0.5
    # Provenance (KTD8) preserved on each judged entry.
    assert result["outliers"][0]["persona_id"] == "p1"
    assert result["outliers"][0]["constraint_id"] == "c1"
    assert result["outliers"][1]["persona_id"] == "p2"


def test_judge_outliers_empty_list():
    result = judge.judge_outliers("problem", [], call_fn=lambda **_k: {})
    assert result["count"] == 0
    assert result["mean"] == {"feasibility": 0.0, "effectiveness": 0.0, "realism": 0.0}


def test_judge_outliers_custom_criteria():
    def call_fn(**_kwargs):
        return {"novelty": 0.7}

    result = judge.judge_outliers(
        "problem",
        [{"text": "x"}],
        call_fn=call_fn,
        criteria={"novelty": "how surprising the idea is"},
    )
    assert result["mean"] == {"novelty": 0.7}
    assert list(result["criteria"]) == ["novelty"]
