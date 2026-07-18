"""Tests for the U9 offline evaluation layer.

Maps 1:1 to the plan doc's U9 test scenarios. All LLM/entailment calls are
mocked per the plan's explicit instruction — nothing here makes a real API
call or loads a real model.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import datasets as macgyver_datasets
import judge as judge_module
import run_eval


# --- Shared fixtures / mock entailment backend -----------------------
def jaccard_entailment(threshold: float = 0.5):
    """A mock 'entailment' backend: two texts entail each other when their
    word-sets overlap above ``threshold`` (Jaccard). Stands in for
    creativity-eval's real DeBERTa-NLI / GPT-4o entailment backends, which
    this test suite must not call (mocked per the plan's instruction).
    """

    def _fn(a: str, b: str) -> bool:
        wa = set(a.lower().split())
        wb = set(b.lower().split())
        if not wa or not wb:
            return False
        overlap = len(wa & wb) / len(wa | wb)
        return overlap >= threshold

    return _fn


DIVERSE_IDEAS = [
    "Use the bicycle inner tube as a makeshift seal for the leaking pipe.",
    "Melt the wax candle to plug the gap between the boards outside.",
    "Weave the garden wire into a splint for the broken chair leg.",
    "Freeze a water balloon overnight to make an emergency ice pack.",
    "Repurpose the umbrella spokes as tent stakes for the campsite.",
    "Stack the phone books to reach the shelf above the doorway.",
]

NEAR_DUPLICATE_IDEAS = [
    "Use duct tape to seal the leaking pipe under the sink.",
    "Use some duct tape to seal the leak in the pipe under the sink.",
    "Duct tape can seal the leaking pipe below the sink.",
    "Seal the pipe leak under the sink using duct tape.",
    "Apply duct tape under the sink to seal the leaking pipe.",
    "Under the sink, duct tape seals the leaking pipe well.",
]

# Deliberately incoherent word-salad: unrelated nouns strung together with
# almost no function words, mirroring genuinely nonsensical/off-topic output
# rather than a topically diverse-but-sensible idea set.
WORD_SALAD_IDEAS = [
    "Banana quantum stapler moist Tuesday recursion.",
    "Kettle asphalt lunar giraffe combustion velvet.",
    "Xylophone thunder pickle satellite marble drought.",
    "Anchovy glacier trombone static orchid vinegar.",
    "Compass turnip nebula caramel forklift whisper.",
    "Sandpaper octopus quartz bicycle nostalgia ember.",
]


# --- 1. Semantic entropy monotonicity (R23) ---------------------------
def test_semantic_entropy_monotonicity_diverse_beats_near_duplicate():
    entails = jaccard_entailment()
    diverse = run_eval.semantic_entropy(DIVERSE_IDEAS, entails)
    near_dup = run_eval.semantic_entropy(NEAR_DUPLICATE_IDEAS, entails)

    assert diverse["num_clusters"] > near_dup["num_clusters"]
    assert diverse["entropy"] > near_dup["entropy"]


# --- 2. Entropy noise control (R23 / KTD11(d)) -------------------------
def test_entropy_noise_control_distinguishes_scattered_noise():
    entails = jaccard_entailment()

    diverse_entropy = run_eval.semantic_entropy(DIVERSE_IDEAS, entails)
    salad_entropy = run_eval.semantic_entropy(WORD_SALAD_IDEAS, entails)

    # Demonstrate the real limitation this test scenario calls out: raw
    # entailment-clustering entropy alone canNOT tell scattered noise apart
    # from genuine diversity -- both score high because neither the diverse
    # nor the word-salad items entail each other under the mock backend.
    assert salad_entropy["entropy"] > 0
    assert diverse_entropy["entropy"] > 0

    # The coherence-proxy fallback (KTD11(d)) is what actually distinguishes
    # them: genuine diverse ideas read as ordinary English sentences
    # (function words present); word-salad does not.
    diverse_reliability = run_eval.entropy_reliable(DIVERSE_IDEAS)
    salad_reliability = run_eval.entropy_reliable(WORD_SALAD_IDEAS)

    assert diverse_reliability["reliable"] is True
    assert diverse_reliability["fallback_to_judge_realism"] is False
    assert salad_reliability["reliable"] is False
    assert salad_reliability["fallback_to_judge_realism"] is True


# --- 3. Baseline sample matching (KTD11(a) / AE5) ----------------------
def test_baseline_matched_sample_count_uses_raw_entropy():
    entails = jaccard_entailment()

    def matched_sampler(k: int) -> list[str]:
        assert k == len(DIVERSE_IDEAS)
        return list(NEAR_DUPLICATE_IDEAS[:k])

    result = run_eval.compare_swarm_vs_baseline(DIVERSE_IDEAS, matched_sampler, entails)

    assert result["sample_matched"] is True
    assert result["metric_used"] == "entropy"
    assert result["swarm"]["n"] == result["baseline"]["n"]


def test_baseline_mismatched_sample_count_falls_back_to_normalized_entropy():
    entails = jaccard_entailment()

    # Sampler deliberately returns fewer items than the swarm's returned
    # count -- a 1-vs-N-shaped mismatch. Without a normalization step, the
    # raw-entropy comparison would be measuring sample count, not per-sample
    # diversity (exactly the failure mode KTD11(a) forbids).
    def mismatched_sampler(k: int) -> list[str]:
        return list(NEAR_DUPLICATE_IDEAS[:2])

    result = run_eval.compare_swarm_vs_baseline(DIVERSE_IDEAS, mismatched_sampler, entails)

    assert result["swarm"]["n"] != result["baseline"]["n"]
    assert result["sample_matched"] is False
    # This is the crux: the comparison must use the normalized field, not
    # raw entropy, once counts diverge.
    assert result["metric_used"] == "normalized_entropy"
    expected_delta = (
        result["swarm"]["normalized_entropy"] - result["baseline"]["normalized_entropy"]
    )
    assert result["delta"] == pytest.approx(expected_delta)
    # Sanity: the delta must NOT equal the raw (unnormalized) difference,
    # proving normalization was actually applied and not just labeled.
    raw_delta = result["swarm"]["entropy"] - result["baseline"]["entropy"]
    assert result["delta"] != pytest.approx(raw_delta)


# --- 4. Judge wiring (R24) ----------------------------------------------
def test_judge_run_judge_normalizes_kit_shaped_verdicts():
    def mock_call_fn(*, problem, solution, criteria_definitions, **kwargs):
        assert set(criteria_definitions) == {"feasibility", "effectiveness", "realism"}
        return {
            "feasibility": 1, "feasibilityconf": 0.9,
            "effectiveness": 0, "effectivenessconf": 0.4,
            "realism": 1, "realismconf": 0.7,
        }

    result = judge_module.run_judge(
        "problem text", "solution text", call_fn=mock_call_fn
    )

    assert result["feasibility"] == pytest.approx(0.9)
    assert result["effectiveness"] == pytest.approx(1.0 - 0.4)
    assert result["realism"] == pytest.approx(0.7)
    assert set(["feasibility", "effectiveness", "realism"]).issubset(result)


def test_judge_run_judge_passes_through_convenience_float_shape():
    def mock_call_fn(**kwargs):
        return {"feasibility": 0.8, "effectiveness": 0.5, "realism": 0.3}

    result = judge_module.run_judge("p", "s", call_fn=mock_call_fn)
    assert result["feasibility"] == pytest.approx(0.8)
    assert result["effectiveness"] == pytest.approx(0.5)
    assert result["realism"] == pytest.approx(0.3)


def test_judge_outliers_preserves_provenance_and_computes_mean():
    def mock_call_fn(**kwargs):
        return {"feasibility": 1.0, "effectiveness": 0.5, "realism": 0.0}

    outliers = [
        {"text": "idea one", "persona_id": "p1", "constraint_id": "c1"},
        {"text": "idea two", "persona_id": "p2", "constraint_id": "c2"},
    ]
    result = judge_module.judge_outliers("problem", outliers, call_fn=mock_call_fn)

    assert result["count"] == 2
    assert result["outliers"][0]["persona_id"] == "p1"
    assert result["outliers"][1]["constraint_id"] == "c2"
    assert result["mean"]["feasibility"] == pytest.approx(1.0)
    assert result["mean"]["effectiveness"] == pytest.approx(0.5)
    assert result["mean"]["realism"] == pytest.approx(0.0)


def test_judge_default_call_fn_raises_instead_of_faking_a_score():
    with pytest.raises(RuntimeError, match="no real LLM backend wired"):
        judge_module.run_judge("problem", "solution")


# --- 5. Dataset load (R25) -----------------------------------------------
def test_dataset_load_yields_well_formed_macgyver_problem():
    problems = macgyver_datasets.load_problems()
    assert len(problems) >= 1
    first = problems[0]
    assert isinstance(first.problem, str) and first.problem.strip()
    assert isinstance(first.reference_solution, str) and first.reference_solution.strip()
    assert isinstance(first.solvable, bool)


def test_dataset_get_problem_and_format_prompt():
    problem = macgyver_datasets.get_problem("avocado-pit")
    prompt = macgyver_datasets.format_prompt(problem)
    assert "avocado" in prompt.lower()
    assert "MacGyver" in prompt or "Macgyver" in prompt
    assert "### Problem:" in prompt


def test_dataset_load_respects_limit():
    problems = macgyver_datasets.load_problems(limit=1)
    assert len(problems) == 1


# --- 6. Isolation: scripts/filter.py must not import eval/ (R26) -------
def test_filter_py_does_not_import_eval():
    filter_path = (
        Path(__file__).resolve().parents[2] / "scripts" / "filter.py"
    )
    assert filter_path.exists(), f"expected {filter_path} to exist"

    tree = ast.parse(filter_path.read_text(), filename=str(filter_path))
    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported_modules.add(node.module)

    forbidden = {m for m in imported_modules if m == "eval" or m.startswith("eval.")}
    assert not forbidden, (
        f"scripts/filter.py must never import the eval/ layer (R26); "
        f"found: {forbidden}"
    )


# --- 7. Health telemetry present on every outcome (KTD11(c) / AE6) -----
def test_health_telemetry_present_on_successful_outcome():
    entails = jaccard_entailment()

    def sampler(k: int) -> list[str]:
        return list(NEAR_DUPLICATE_IDEAS[:k])

    def judge_fn(problem, outliers):
        return judge_module.judge_outliers(
            problem, outliers,
            call_fn=lambda **kw: {"feasibility": 0.9, "effectiveness": 0.8, "realism": 0.7},
        )

    telemetry = run_eval.build_health_telemetry(scheduled=24, returned=22)
    result = run_eval.run_eval(
        problem="a MacGyver problem",
        ideas=DIVERSE_IDEAS,
        outliers=[{"text": "outlier idea", "persona_id": "p1", "constraint_id": "c1"}],
        baseline_sampler=sampler,
        entailment_fn=entails,
        judge_fn=judge_fn,
        health_telemetry=telemetry,
    )

    assert "health_telemetry" in result
    assert result["health_telemetry"]["scheduled"] == 24
    assert result["health_telemetry"]["returned"] == 22
    assert result["verdict"] != "inconclusive"


def test_health_telemetry_degraded_marks_verdict_inconclusive_even_with_strong_result():
    entails = jaccard_entailment()

    def sampler(k: int) -> list[str]:
        return list(NEAR_DUPLICATE_IDEAS[:k])

    def judge_fn(problem, outliers):
        return judge_module.judge_outliers(
            problem, outliers,
            call_fn=lambda **kw: {"feasibility": 0.9, "effectiveness": 0.9, "realism": 0.9},
        )

    # Degraded telemetry: low yield ratio despite a strong-looking diversity
    # result (swarm is diverse, baseline is near-duplicate -- swarm should
    # "win" on entropy). KTD11(c) requires this still reads as inconclusive.
    telemetry = run_eval.build_health_telemetry(scheduled=24, returned=10)
    assert run_eval.telemetry_degraded(telemetry) is True

    result = run_eval.run_eval(
        problem="a MacGyver problem",
        ideas=DIVERSE_IDEAS,
        outliers=[{"text": "outlier idea", "persona_id": "p1", "constraint_id": "c1"}],
        baseline_sampler=sampler,
        entailment_fn=entails,
        judge_fn=judge_fn,
        health_telemetry=telemetry,
    )

    assert result["diversity"]["swarm_exceeds_baseline"] is True
    assert result["verdict"] == "inconclusive"
    assert result["health_telemetry"]["yield_ratio"] < run_eval.DEFAULT_YIELD_FLOOR


def test_telemetry_degraded_on_high_schema_rejections():
    telemetry = run_eval.build_health_telemetry(
        scheduled=24, returned=24, schema_rejections=10
    )
    assert run_eval.telemetry_degraded(telemetry) is True


def test_telemetry_not_degraded_on_healthy_run():
    telemetry = run_eval.build_health_telemetry(scheduled=24, returned=23, schema_rejections=0)
    assert run_eval.telemetry_degraded(telemetry) is False
