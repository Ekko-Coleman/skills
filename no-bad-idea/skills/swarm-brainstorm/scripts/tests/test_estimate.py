"""Tests for the Stage 2 cost guardrails (per-run agent ledger + cost estimate).

The five scenarios below map 1:1 to the plan doc's U5 test scenarios. The
tier/mixed-model-fleet sections further down cover the size-tier upgrade
(see the plan's "Pinned contracts" for `estimate.py`).
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

import estimate


# --- 1. Counter enforcement (R11) -------------------------------------------
def test_check_and_spend_allow_up_to_ceiling_then_deny(tmp_path):
    run_dir = tmp_path / "run-1"
    ceiling = 5

    for i in range(ceiling):
        preview = estimate.check(run_dir, 1, hard_ceiling=ceiling)
        assert preview.allowed is True
        committed = estimate.spend(run_dir, 1, hard_ceiling=ceiling, stage="swarm")
        assert committed.allowed is True
        assert committed.count == i + 1

    # The next spawn would cross the ceiling -> denied, count unchanged.
    denied_preview = estimate.check(run_dir, 1, hard_ceiling=ceiling)
    assert denied_preview.allowed is False
    assert denied_preview.count == ceiling

    denied_spend = estimate.spend(run_dir, 1, hard_ceiling=ceiling, stage="swarm")
    assert denied_spend.allowed is False
    assert denied_spend.count == ceiling

    ledger = json.loads((run_dir / "ledger.json").read_text())
    assert ledger["count"] == ceiling
    assert len(ledger["spends"]) == ceiling  # the denied spend was never recorded


def test_spend_denies_a_batch_that_would_cross_the_ceiling_no_partial_commit(tmp_path):
    run_dir = tmp_path / "run-2"
    estimate.spend(run_dir, 18, hard_ceiling=20)

    denied = estimate.spend(run_dir, 5, hard_ceiling=20)  # 18 + 5 = 23 > 20
    assert denied.allowed is False
    assert denied.count == 18  # unchanged, no partial spend

    exact = estimate.spend(run_dir, 2, hard_ceiling=20)  # 18 + 2 = 20, exactly at ceiling
    assert exact.allowed is True
    assert exact.count == 20


def test_check_never_persists_to_the_ledger(tmp_path):
    run_dir = tmp_path / "run-check-only"
    estimate.check(run_dir, 3, hard_ceiling=10)
    assert not (run_dir / "ledger.json").exists()


# --- 2. Confirm threshold (AE2) ---------------------------------------------
@pytest.mark.parametrize("size", [0, 1, 24, 49, 50])
def test_sizes_at_or_below_confirm_threshold_need_no_confirmation(size):
    verdict = estimate.classify_request(size)
    assert verdict.status == estimate.STATUS_OK


@pytest.mark.parametrize("size", [51, 75, 150, 200])
def test_sizes_above_confirm_threshold_require_confirmation(size):
    verdict = estimate.classify_request(size)
    assert verdict.status == estimate.STATUS_CONFIRM


# --- 3. Shared counter --------------------------------------------------------
def test_calibration_swarm_and_retry_share_one_counter_and_retry_is_refused(tmp_path):
    run_dir = tmp_path / "run-3"
    ceiling = 10

    cal = estimate.spend(run_dir, 4, hard_ceiling=ceiling, stage="calibration")
    assert cal.allowed is True
    assert cal.count == 4

    swarm = estimate.spend(run_dir, 4, hard_ceiling=ceiling, stage="swarm")
    assert swarm.allowed is True
    assert swarm.count == 8

    retry = estimate.spend(run_dir, 3, hard_ceiling=ceiling, stage="retry")
    assert retry.allowed is False  # 8 + 3 = 11 > 10, counter is exhausted
    assert retry.count == 8

    ledger = json.loads((run_dir / "ledger.json").read_text())
    assert ledger["count"] == 8
    stages = [entry["stage"] for entry in ledger["spends"]]
    assert stages == ["calibration", "swarm"]  # the denied retry was never recorded

    # A smaller retry that fits the remaining headroom is allowed.
    small_retry = estimate.spend(run_dir, 2, hard_ceiling=ceiling, stage="retry")
    assert small_retry.allowed is True
    assert small_retry.count == 10


# --- 4. Estimate refinement (R9) ---------------------------------------------
def test_calibration_actuals_refine_the_pre_run_estimate():
    pre_run = estimate.estimate_cost(24)
    assert pre_run.source == "assumption"
    assert pre_run.tokens_in_per_agent == estimate.DEFAULT_TOKENS_IN_PER_AGENT

    actuals = {"agents": 4, "input_tokens": 4 * 300, "output_tokens": 4 * 90}
    refined = estimate.refine_estimate(24, actuals)
    assert refined.source == "calibration_actuals"
    assert refined.agents == 24
    assert refined.tokens_in_per_agent == 300
    assert refined.tokens_out_per_agent == 90

    # The refined estimate reflects the measured actuals, not the pre-run guess.
    assert refined.estimated_cost_usd != pre_run.estimated_cost_usd
    assert refined.estimated_input_tokens == 24 * 300


def test_refine_estimate_rejects_zero_agent_calibration_batch():
    with pytest.raises(ValueError):
        estimate.refine_estimate(24, {"agents": 0, "input_tokens": 0, "output_tokens": 0})


# --- 5. Edge cases -------------------------------------------------------------
def test_classify_size_zero_and_one():
    assert estimate.classify_request(0).status == estimate.STATUS_OK
    assert estimate.classify_request(1).status == estimate.STATUS_OK


def test_classify_size_exactly_at_confirm_threshold_boundary():
    assert estimate.classify_request(50).status == estimate.STATUS_OK
    assert estimate.classify_request(51).status == estimate.STATUS_CONFIRM


def test_classify_size_exactly_at_hard_ceiling_boundary():
    assert estimate.classify_request(200).status == estimate.STATUS_CONFIRM
    assert estimate.classify_request(201).status == estimate.STATUS_REJECTED


def test_classify_size_far_above_hard_ceiling_is_rejected():
    assert estimate.classify_request(500).status == estimate.STATUS_REJECTED


def test_classify_negative_size_raises():
    with pytest.raises(ValueError):
        estimate.classify_request(-1)


def test_classify_respects_custom_thresholds():
    verdict = estimate.classify_request(30, confirm_threshold=10, hard_ceiling=40)
    assert verdict.status == estimate.STATUS_CONFIRM
    verdict = estimate.classify_request(41, confirm_threshold=10, hard_ceiling=40)
    assert verdict.status == estimate.STATUS_REJECTED


def test_check_and_spend_with_zero_and_ceiling_zero(tmp_path):
    run_dir = tmp_path / "run-zero"
    # Spending 0 agents is always allowed and never changes the count.
    result = estimate.spend(run_dir, 0, hard_ceiling=200)
    assert result.allowed is True
    assert result.count == 0

    # A ceiling of 0 refuses any positive spend.
    result = estimate.spend(run_dir, 1, hard_ceiling=0)
    assert result.allowed is False
    assert result.count == 0


# --- CLI smoke -----------------------------------------------------------------
def test_cli_gate_reports_confirmation_required_for_51(capsys):
    exit_code = estimate.main(["gate", "51"])
    assert exit_code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == estimate.STATUS_CONFIRM


def test_cli_gate_rejects_500_before_any_workflow_launches(capsys):
    exit_code = estimate.main(["gate", "500"])
    assert exit_code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == estimate.STATUS_REJECTED


def test_cli_spend_then_check_round_trip(tmp_path, capsys):
    run_dir = tmp_path / "run-cli"
    estimate.main(["spend", str(run_dir), "3", "--hard-ceiling", "5", "--stage", "swarm"])
    capsys.readouterr()

    estimate.main(["check", str(run_dir), "1", "--hard-ceiling", "5"])
    out = json.loads(capsys.readouterr().out)
    assert out["allowed"] is True
    assert out["count"] == 4

    ledger = json.loads((run_dir / "ledger.json").read_text())
    assert ledger["count"] == 3  # check() in the CLI must not have persisted


def test_cli_estimate_and_refine(capsys):
    estimate.main(["estimate", "24"])
    pre_run = json.loads(capsys.readouterr().out)
    assert pre_run["source"] == "assumption"

    estimate.main(["refine", "24", "4", "1200", "360"])
    refined = json.loads(capsys.readouterr().out)
    assert refined["source"] == "calibration_actuals"
    assert refined["tokens_in_per_agent"] == 300
    assert refined["tokens_out_per_agent"] == 90


# --- 6. Size tiers / mixed-model fleet ---------------------------------------
@pytest.mark.parametrize(
    "alias,expected_tier",
    [
        ("s", "s"),
        ("small", "s"),
        ("S", "s"),
        ("SMALL", "s"),
        ("m", "m"),
        ("medium", "m"),
        ("l", "l"),
        ("large", "l"),
        ("xl", "xl"),
        ("huge", "xl"),
    ],
)
def test_resolve_tier_aliases_case_insensitive(alias, expected_tier):
    resolution = estimate.resolve_tier(alias)
    assert resolution.tier == expected_tier
    assert resolution.fleet == estimate.TIER_FLEETS[expected_tier]
    assert resolution.total == sum(estimate.TIER_FLEETS[expected_tier].values())


def test_resolve_tier_none_and_empty_default_to_default_tier():
    assert estimate.resolve_tier(None).tier == estimate.DEFAULT_TIER
    assert estimate.resolve_tier("").tier == estimate.DEFAULT_TIER
    assert estimate.resolve_tier("   ").tier == estimate.DEFAULT_TIER


@pytest.mark.parametrize(
    "spec,expected_tier",
    [
        (0, "s"),
        ("0", "s"),
        (14, "s"),
        (21, "s"),  # exact tie between s(14) and m(28) -> smaller tier
        ("21", "s"),
        (28, "m"),
        (56, "l"),
        (112, "xl"),
        (200, "xl"),
    ],
)
def test_resolve_tier_numeric_mapping(spec, expected_tier):
    assert estimate.resolve_tier(spec).tier == expected_tier


def test_resolve_tier_negative_raises():
    with pytest.raises(ValueError):
        estimate.resolve_tier(-1)
    with pytest.raises(ValueError):
        estimate.resolve_tier("-5")


def test_resolve_tier_unrecognized_string_raises():
    with pytest.raises(ValueError):
        estimate.resolve_tier("not-a-tier")


def test_l_and_xl_totals_require_confirmation_s_and_m_do_not():
    for tier, expected_status in (
        ("s", estimate.STATUS_OK),
        ("m", estimate.STATUS_OK),
        ("l", estimate.STATUS_CONFIRM),
        ("xl", estimate.STATUS_CONFIRM),
    ):
        resolution = estimate.resolve_tier(tier)
        verdict = estimate.classify_request(resolution.total)
        assert verdict.status == expected_status
    # Nothing in the tier table exceeds the 200 hard ceiling.
    assert estimate.classify_request(estimate.resolve_tier("xl").total).status != estimate.STATUS_REJECTED


@pytest.mark.parametrize("tier", ["s", "m", "l", "xl"])
def test_model_sequence_length_and_per_model_counts(tier):
    fleet = estimate.TIER_FLEETS[tier]
    sequence = estimate.model_sequence(fleet)
    assert len(sequence) == sum(fleet.values())
    for model, count in fleet.items():
        assert sequence.count(model) == count
    # No unexpected models sneak in.
    assert set(sequence) == set(fleet.keys())


def test_model_sequence_is_deterministic():
    fleet = estimate.TIER_FLEETS["m"]
    first = estimate.model_sequence(fleet)
    second = estimate.model_sequence(dict(fleet))  # fresh dict, same content
    assert first == second


def test_model_sequence_tier_s_interleaves_rather_than_blocks():
    sequence = estimate.model_sequence(estimate.TIER_FLEETS["s"])

    # The naive "blocked" layout the plan explicitly rules out.
    blocked = ["opus"] + ["sonnet"] * 3 + ["haiku"] * 10
    assert sequence != blocked

    # First three agents are not all the same model.
    assert len(set(sequence[:3])) > 1

    # Haiku (10 of 14) never runs more than 4 in a row.
    max_run = 0
    current_run = 0
    for model in sequence:
        if model == "haiku":
            current_run += 1
            max_run = max(max_run, current_run)
        else:
            current_run = 0
    assert max_run <= 4


def test_estimate_fleet_cost_hand_computed():
    fleet = estimate.TIER_FLEETS["s"]  # opus=1, sonnet=3, haiku=10
    result = estimate.estimate_fleet_cost(
        fleet,
        tokens_in_per_agent=estimate.DEFAULT_TOKENS_IN_PER_AGENT,  # 150
        tokens_out_per_agent=estimate.DEFAULT_TOKENS_OUT_PER_AGENT,  # 60
    )

    # opus: 1 agent, 150 in / 60 out @ (5, 25) $/MTok
    #   = 150/1e6*5 + 60/1e6*25 = 0.00075 + 0.0015 = 0.00225
    assert result["per_model"]["opus"] == {"agents": 1, "cost_usd": pytest.approx(0.00225)}

    # sonnet: 3 agents, 450 in / 180 out @ (3, 15) $/MTok
    #   = 450/1e6*3 + 180/1e6*15 = 0.00135 + 0.0027 = 0.00405
    assert result["per_model"]["sonnet"] == {"agents": 3, "cost_usd": pytest.approx(0.00405)}

    # haiku: 10 agents, 1500 in / 600 out @ (1, 5) $/MTok
    #   = 1500/1e6*1 + 600/1e6*5 = 0.0015 + 0.003 = 0.0045
    assert result["per_model"]["haiku"] == {"agents": 10, "cost_usd": pytest.approx(0.0045)}

    assert result["total_cost_usd"] == pytest.approx(0.00225 + 0.00405 + 0.0045)


def test_refine_fleet_estimate_applies_haiku_measured_average_per_model_price():
    remaining = {"opus": 1, "sonnet": 1, "haiku": 1}
    # Haiku-only calibration probe: 4 agents, 1200 in / 400 out total.
    actuals = {"agents": 4, "input_tokens": 1200, "output_tokens": 400}
    refined = estimate.refine_fleet_estimate(remaining, actuals)

    avg_in, avg_out = 300.0, 100.0  # 1200/4, 400/4
    for model, (price_in, price_out) in estimate.MODEL_PRICES_PER_MTOK.items():
        expected_cost = (avg_in / 1_000_000) * price_in + (avg_out / 1_000_000) * price_out
        assert refined["per_model"][model]["cost_usd"] == pytest.approx(expected_cost)
        assert refined["per_model"][model]["agents"] == 1


def test_refine_fleet_estimate_rejects_zero_agent_calibration_batch():
    with pytest.raises(ValueError):
        estimate.refine_fleet_estimate(
            estimate.TIER_FLEETS["s"], {"agents": 0, "input_tokens": 0, "output_tokens": 0}
        )


@pytest.mark.parametrize("spec,expected_tier,expects_confirm", [
    ("s", "s", False),
    ("large", "l", True),
    ("xl", "xl", True),
])
def test_cli_tier_subcommand_json_shape(spec, expected_tier, expects_confirm):
    script = Path(__file__).resolve().parent.parent / "estimate.py"
    proc = subprocess.run(
        [sys.executable, str(script), "tier", spec],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)

    assert set(out.keys()) == {"tier", "fleet", "total", "model_sequence", "gate", "estimate"}
    assert out["tier"] == expected_tier
    assert out["fleet"] == estimate.TIER_FLEETS[expected_tier]
    assert out["total"] == sum(estimate.TIER_FLEETS[expected_tier].values())
    assert len(out["model_sequence"]) == out["total"]
    assert (out["gate"]["status"] == estimate.STATUS_CONFIRM) is expects_confirm
    assert out["estimate"]["total_cost_usd"] >= 0
    assert set(out["estimate"]["per_model"].keys()) == set(out["fleet"].keys())


# --- 7. Ledger: new stage labels ("council", "synthesis") --------------------
@pytest.mark.parametrize("stage,n", [("council", 6), ("synthesis", 1)])
def test_spend_accepts_council_and_synthesis_stage_labels(tmp_path, stage, n):
    run_dir = tmp_path / f"run-{stage}"
    result = estimate.spend(run_dir, n, hard_ceiling=200, stage=stage)
    assert result.allowed is True
    assert result.count == n

    ledger = json.loads((run_dir / "ledger.json").read_text())
    assert ledger["count"] == n
    assert ledger["spends"] == [{"stage": stage, "n": n, "count_after": n}]


def test_cli_spend_with_stage_council(tmp_path, capsys):
    run_dir = tmp_path / "run-cli-council"
    estimate.main(["spend", str(run_dir), "6", "--hard-ceiling", "200", "--stage", "council"])
    out = json.loads(capsys.readouterr().out)
    assert out["allowed"] is True
    assert out["stage"] == "council"
    assert out["count"] == 6
