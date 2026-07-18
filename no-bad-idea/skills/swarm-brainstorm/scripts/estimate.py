"""Stage 2 cost guardrails — the scripted per-run agent counter (KTD4/KTD9).

Per KTD9, budget arithmetic that decides whether to spawn more paid agents is
not something an LLM following prose should be trusted to track across a
multi-stage run. This module owns that arithmetic instead:

- ``classify_request`` — the Stage 0 go/no-go: does a requested swarm size
  need explicit user confirmation, or is it outright rejected before any
  workflow launches? (R8, R10, R11, AE2)
- ``check`` / ``spend`` — the single per-run agent counter (R11). Calibration
  batches, the main swarm, and any blob retry all decrement the *same*
  counter, persisted as ``ledger.json`` in the run directory, so nothing about
  "how many agents has this run spawned" is ever re-derived from prose
  reasoning. ``check`` previews an operation without persisting it; ``spend``
  commits it. Both report an allow/deny verdict and the resulting count (KTD9).
- ``estimate_cost`` / ``refine_estimate`` — a rough pre-run cost/quota
  projection (R9) from per-agent token assumptions, refined mid-run once the
  calibration batch's measured actuals are known, so the number the user
  confirms against before the main swarm reflects observed token use rather
  than a pre-run guess.

All threshold/assumption values (default size, confirm threshold, hard
ceiling, per-agent token assumptions, per-token price) are config, exposed as
function parameters with defaults — never hardcoded inline in the decision
logic. The per-agent token/price defaults below are directional placeholders
(untested against real swarm output); the calibration-refinement path exists
specifically so a run does not have to rely on them past its first batch.

This module makes no confirmation-UX decisions of its own (e.g. what to do
when a user declines to confirm) — that is SKILL.md's job. It only exposes
the classification and arithmetic cleanly enough that SKILL.md can shell out
to it (KTD9) instead of doing the accounting in prose.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

# --- Tunable defaults --------------------------------------------------------
# Config, not hardcoded law (KTD4). These are the plan's ~24 / ~50 / ~200
# numbers, exposed as function-parameter defaults below rather than baked
# into the decision logic.
DEFAULT_RUN_SIZE = 24
DEFAULT_CONFIRM_THRESHOLD = 50
DEFAULT_HARD_CEILING = 200

# Rough per-agent token assumptions for the pre-run cost estimate (R9). These
# are directional placeholders pending real measurement — see
# `refine_estimate`, which replaces them with the calibration batch's
# measured actuals mid-run. Swarm agents get a short persona + constraints +
# problem slice prompt (R4) and emit one or two sentences (R5), so both sides
# of the estimate are intentionally small.
DEFAULT_TOKENS_IN_PER_AGENT = 150.0
DEFAULT_TOKENS_OUT_PER_AGENT = 60.0

# Rough $ per million tokens, Haiku-class pricing order of magnitude. Also a
# placeholder — pass real rates via the keyword arguments if/when they matter
# more than the relative "did the estimate change" signal.
DEFAULT_PRICE_PER_MTOK_IN = 1.0
DEFAULT_PRICE_PER_MTOK_OUT = 5.0

LEDGER_FILENAME = "ledger.json"

STATUS_OK = "no_confirmation_needed"
STATUS_CONFIRM = "confirmation_required"
STATUS_REJECTED = "rejected"

# --- Size tiers / mixed-model fleet -----------------------------------------
# Config, not hardcoded law (KTD4) — a t-shirt-size fleet composition replaces
# the old single `size:N` haiku-only count. Coordinator roles (orchestrator,
# validators, aggregators, judges, synthesis, council) run on the active
# session model and are not part of these fleets; these counts are purely the
# swarm/persona agents that need an explicit per-agent model assignment.
TIER_FLEETS: dict[str, dict[str, int]] = {
    "s": {"opus": 1, "sonnet": 3, "haiku": 10},
    "m": {"opus": 2, "sonnet": 6, "haiku": 20},
    "l": {"opus": 4, "sonnet": 12, "haiku": 40},
    "xl": {"opus": 8, "sonnet": 24, "haiku": 80},
}

# Case-insensitive alias -> canonical tier key.
TIER_ALIASES: dict[str, str] = {
    "s": "s",
    "small": "s",
    "m": "m",
    "medium": "m",
    "l": "l",
    "large": "l",
    "xl": "xl",
    "huge": "xl",
}

DEFAULT_TIER = "s"

# Rough $ per million tokens, one (input, output) pair per model. Config, not
# law — directional placeholders matching current list-price order of
# magnitude; pass real rates via the `prices` keyword arguments if/when they
# matter more than the relative "did the estimate change" signal.
MODEL_PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    "haiku": (1.0, 5.0),
    "sonnet": (3.0, 15.0),
    "opus": (5.0, 25.0),
}


# --- Data structures ---------------------------------------------------------
@dataclass
class GateVerdict:
    """The Stage 0 classification of a requested swarm size.

    ``status`` is one of ``STATUS_OK``, ``STATUS_CONFIRM``, or
    ``STATUS_REJECTED``. This function does not decide what SKILL.md does
    with a ``STATUS_CONFIRM`` or ``STATUS_REJECTED`` verdict (the decline
    branch offering "proceed at default" or "abort" is SKILL.md's job, per
    the plan's U5 Approach) — it only classifies.
    """

    status: str
    requested_size: int
    default_size: int
    confirm_threshold: int
    hard_ceiling: int


@dataclass
class SpendResult:
    """Outcome of a `check` or `spend` call against the per-run ledger.

    ``count`` is the ledger's agent count after this operation: for `spend`,
    that is the actual persisted count (unchanged if denied — a denied spend
    never partially commits); for `check`, it is the hypothetical count the
    operation would produce if it were allowed (unchanged from the current
    persisted count if denied). Either way, "the updated count" per KTD9 is
    always in this field.
    """

    allowed: bool
    count: int
    requested: int
    stage: str | None
    hard_ceiling: int
    remaining: int


@dataclass
class TierResolution:
    """The result of resolving a tier spec (alias or number) to a fleet.

    ``tier`` is the canonical tier key (``"s"``, ``"m"``, ``"l"``, or
    ``"xl"``); ``fleet`` is that tier's ``{model: count}`` composition;
    ``total`` is the sum of the fleet's counts (14/28/56/112).
    """

    tier: str
    fleet: dict[str, int]
    total: int


@dataclass
class CostEstimate:
    """A rough cost/quota projection for a given agent count.

    ``source`` is ``"assumption"`` for a pre-run estimate built from the
    default per-agent token assumptions, or ``"calibration_actuals"`` once
    `refine_estimate` has replaced those assumptions with the calibration
    batch's measured averages.
    """

    agents: int
    tokens_in_per_agent: float
    tokens_out_per_agent: float
    estimated_input_tokens: float
    estimated_output_tokens: float
    estimated_cost_usd: float
    source: str


# --- Stage 0: request classification (R8, R10, R11, AE2) --------------------
def classify_request(
    requested_size: int,
    *,
    default_size: int = DEFAULT_RUN_SIZE,
    confirm_threshold: int = DEFAULT_CONFIRM_THRESHOLD,
    hard_ceiling: int = DEFAULT_HARD_CEILING,
) -> GateVerdict:
    """Classify a requested swarm size against the confirm threshold and ceiling.

    - ``requested_size <= confirm_threshold`` -> no confirmation needed.
    - ``confirm_threshold < requested_size <= hard_ceiling`` -> confirmation
      required before any spawning begins (R10, AE2).
    - ``requested_size > hard_ceiling`` -> rejected outright, before any
      workflow launches (R11). A request exactly at the ceiling is NOT
      rejected — "a spawn that would push the counter *past* ~200" (per the
      plan) is what's refused; landing exactly on it is not past it.

    Raises ``ValueError`` for a negative size — there is no sensible
    classification for a swarm of negative size.
    """
    if requested_size < 0:
        raise ValueError("requested_size must be >= 0")

    if requested_size > hard_ceiling:
        status = STATUS_REJECTED
    elif requested_size > confirm_threshold:
        status = STATUS_CONFIRM
    else:
        status = STATUS_OK

    return GateVerdict(
        status=status,
        requested_size=requested_size,
        default_size=default_size,
        confirm_threshold=confirm_threshold,
        hard_ceiling=hard_ceiling,
    )


# --- Per-run agent ledger (R11, KTD9) ----------------------------------------
def _ledger_path(run_dir: Path | str) -> Path:
    return Path(run_dir) / LEDGER_FILENAME


def _load_ledger(run_dir: Path | str) -> dict[str, Any]:
    path = _ledger_path(run_dir)
    if not path.exists():
        return {"count": 0, "spends": []}
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        return {"count": 0, "spends": []}
    data.setdefault("count", 0)
    data.setdefault("spends", [])
    return data


def _save_ledger(run_dir: Path | str, ledger: dict[str, Any]) -> None:
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    _ledger_path(run_dir).write_text(json.dumps(ledger, indent=2, ensure_ascii=False) + "\n")


def _would_exceed(current: int, n: int, hard_ceiling: int) -> tuple[bool, int]:
    """Return (allowed, resulting_count) for spending `n` from `current`."""
    would_be = current + n
    return would_be <= hard_ceiling, would_be


def check(
    run_dir: Path | str,
    n: int = 1,
    *,
    hard_ceiling: int = DEFAULT_HARD_CEILING,
    stage: str | None = None,
) -> SpendResult:
    """Preview spending `n` agents from the run's shared counter, without persisting.

    Reads the current ledger (0 if none exists yet) and reports whether
    spending `n` more would stay within `hard_ceiling`. Does not write
    anything to disk — use `spend` to actually commit.
    """
    current = _load_ledger(run_dir)["count"]
    allowed, would_be = _would_exceed(current, n, hard_ceiling)
    count = would_be if allowed else current
    return SpendResult(
        allowed=allowed,
        count=count,
        requested=n,
        stage=stage,
        hard_ceiling=hard_ceiling,
        remaining=max(hard_ceiling - count, 0),
    )


def spend(
    run_dir: Path | str,
    n: int = 1,
    *,
    hard_ceiling: int = DEFAULT_HARD_CEILING,
    stage: str | None = None,
) -> SpendResult:
    """Commit spending `n` agents from the run's shared counter (R11, KTD9).

    Calibration batches, the main swarm, and any blob retry all call this
    against the same run directory, so they share one counter regardless of
    which stage is spawning. A spend that would cross `hard_ceiling` is
    denied outright and the ledger is left unchanged — there is no partial
    spend. The ledger persists as `ledger.json` inside `run_dir` for
    inspection after the fact.
    """
    ledger = _load_ledger(run_dir)
    current = ledger["count"]
    allowed, would_be = _would_exceed(current, n, hard_ceiling)

    if allowed:
        ledger["count"] = would_be
        ledger["spends"].append({"stage": stage, "n": n, "count_after": would_be})
        _save_ledger(run_dir, ledger)
        count = would_be
    else:
        count = current

    return SpendResult(
        allowed=allowed,
        count=count,
        requested=n,
        stage=stage,
        hard_ceiling=hard_ceiling,
        remaining=max(hard_ceiling - count, 0),
    )


# --- Cost/quota estimate (R9) ------------------------------------------------
def estimate_cost(
    agents: int,
    *,
    tokens_in_per_agent: float = DEFAULT_TOKENS_IN_PER_AGENT,
    tokens_out_per_agent: float = DEFAULT_TOKENS_OUT_PER_AGENT,
    price_per_mtok_in: float = DEFAULT_PRICE_PER_MTOK_IN,
    price_per_mtok_out: float = DEFAULT_PRICE_PER_MTOK_OUT,
    source: str = "assumption",
) -> CostEstimate:
    """Project token/cost use for `agents` swarm agents.

    Defaults to the module's placeholder per-agent token assumptions; pass
    measured values (see `refine_estimate`) once real data exists.
    """
    tokens_in = agents * tokens_in_per_agent
    tokens_out = agents * tokens_out_per_agent
    cost = (tokens_in / 1_000_000) * price_per_mtok_in + (tokens_out / 1_000_000) * price_per_mtok_out
    return CostEstimate(
        agents=agents,
        tokens_in_per_agent=tokens_in_per_agent,
        tokens_out_per_agent=tokens_out_per_agent,
        estimated_input_tokens=tokens_in,
        estimated_output_tokens=tokens_out,
        estimated_cost_usd=round(cost, 6),
        source=source,
    )


def refine_estimate(
    remaining_agents: int,
    calibration_actuals: dict[str, Any],
    *,
    price_per_mtok_in: float = DEFAULT_PRICE_PER_MTOK_IN,
    price_per_mtok_out: float = DEFAULT_PRICE_PER_MTOK_OUT,
) -> CostEstimate:
    """Refine the cost estimate for `remaining_agents` using calibration actuals.

    `calibration_actuals` is `{"agents": int, "input_tokens": int,
    "output_tokens": int}` — measured totals from the calibration batch
    (U6). This replaces the pre-run per-agent token *assumption* with the
    per-agent *average* actually observed, so the estimate the user confirms
    against before the main swarm reflects real usage. Raises `ValueError`
    if the calibration batch reported zero agents (no average can be
    derived).
    """
    measured_agents = calibration_actuals["agents"]
    if measured_agents <= 0:
        raise ValueError("calibration_actuals['agents'] must be > 0 to derive a per-agent average")

    avg_in = calibration_actuals["input_tokens"] / measured_agents
    avg_out = calibration_actuals["output_tokens"] / measured_agents

    return estimate_cost(
        remaining_agents,
        tokens_in_per_agent=avg_in,
        tokens_out_per_agent=avg_out,
        price_per_mtok_in=price_per_mtok_in,
        price_per_mtok_out=price_per_mtok_out,
        source="calibration_actuals",
    )


# --- Size tiers / mixed-model fleet (t-shirt sizes replace raw size:N) ------
def _nearest_tier(n: float) -> str:
    """Map a raw agent count to the tier with the nearest fleet total.

    Exact ties break to the smaller tier (e.g. 21 is equidistant between
    s=14 and m=28 -> "s"). Iterates tiers in ascending-total order and only
    replaces the running best on a *strict* improvement, so the first
    (smaller) tier encountered wins any tie.
    """
    if n < 0:
        raise ValueError("tier spec must be >= 0")

    order = ("s", "m", "l", "xl")
    best_tier: str | None = None
    best_dist: float | None = None
    for tier in order:
        total = sum(TIER_FLEETS[tier].values())
        dist = abs(n - total)
        if best_dist is None or dist < best_dist:
            best_tier = tier
            best_dist = dist
    assert best_tier is not None
    return best_tier


def resolve_tier(spec: str | int | float | None) -> TierResolution:
    """Resolve a tier alias or a raw number into a canonical fleet.

    ``spec`` may be:

    - ``None`` or an empty/whitespace string -> ``DEFAULT_TIER``.
    - A tier alias (case-insensitive): ``s``/``small``, ``m``/``medium``,
      ``l``/``large``, ``xl``/``huge``.
    - An ``int``/``float``, or a string that parses as one -> the tier whose
      fleet total (14/28/56/112) is nearest, ties breaking to the smaller
      tier (KTD4: this is the plan's "raw numbers map to nearest tier"
      decision, not a hardcoded lookup table).

    Raises ``ValueError`` for a negative number or an unrecognized string.
    """
    if spec is None:
        return _tier_resolution(DEFAULT_TIER)

    if isinstance(spec, str):
        normalized = spec.strip()
        if not normalized:
            return _tier_resolution(DEFAULT_TIER)
        alias = TIER_ALIASES.get(normalized.lower())
        if alias is not None:
            return _tier_resolution(alias)
        try:
            numeric: float = float(normalized)
        except ValueError as exc:
            raise ValueError(f"Unrecognized tier spec: {spec!r}") from exc
        return _tier_resolution(_nearest_tier(numeric))

    # int or float
    return _tier_resolution(_nearest_tier(spec))


def _tier_resolution(tier: str) -> TierResolution:
    fleet = dict(TIER_FLEETS[tier])
    return TierResolution(tier=tier, fleet=fleet, total=sum(fleet.values()))


def model_sequence(fleet: dict[str, int]) -> list[str]:
    """Deterministically interleave a fleet into a length-``total`` sequence.

    Uses the largest-remainder round-robin (weighted fair queueing) method:
    at each of the ``total`` slots, the model whose ideal cumulative share
    (``slot_index * model_count / total``) is furthest ahead of its
    allocated-so-far count gets that slot. This spreads models across the
    sequence proportionally instead of blocking them together (e.g. tier s
    is NOT ``["opus", "sonnet", "sonnet", "sonnet"] + ["haiku"] * 10``).

    Deterministic tie-breaks (equal deficit) favor, in order: higher fleet
    count, then model name — so output is stable across calls for the same
    input. Pure function; does not mutate ``fleet``.
    """
    models = sorted(fleet.keys(), key=lambda m: (-fleet[m], m))
    total = sum(fleet.values())
    if total == 0:
        return []

    allocated = {m: 0 for m in models}
    sequence: list[str] = []
    for slot in range(1, total + 1):
        best_model: str | None = None
        best_deficit: float | None = None
        for m in models:
            target = slot * fleet[m] / total
            deficit = target - allocated[m]
            if best_deficit is None or deficit > best_deficit + 1e-9:
                best_model = m
                best_deficit = deficit
        assert best_model is not None
        allocated[best_model] += 1
        sequence.append(best_model)
    return sequence


def estimate_fleet_cost(
    fleet: dict[str, int],
    *,
    tokens_in_per_agent: float = DEFAULT_TOKENS_IN_PER_AGENT,
    tokens_out_per_agent: float = DEFAULT_TOKENS_OUT_PER_AGENT,
    prices: dict[str, tuple[float, float]] = MODEL_PRICES_PER_MTOK,
) -> dict[str, Any]:
    """Project per-model and total token/cost use for a mixed fleet.

    Reuses the same per-agent token assumptions as `estimate_cost` (R9),
    applied per-model at that model's `prices` rate (config, not law — see
    `MODEL_PRICES_PER_MTOK`). Returns
    ``{"per_model": {model: {"agents": n, "cost_usd": x}}, "total_cost_usd": x}``.
    """
    per_model: dict[str, dict[str, Any]] = {}
    total_cost = 0.0
    for model, agents in fleet.items():
        price_in, price_out = prices[model]
        tokens_in = agents * tokens_in_per_agent
        tokens_out = agents * tokens_out_per_agent
        cost = (tokens_in / 1_000_000) * price_in + (tokens_out / 1_000_000) * price_out
        per_model[model] = {"agents": agents, "cost_usd": round(cost, 6)}
        total_cost += cost

    return {"per_model": per_model, "total_cost_usd": round(total_cost, 6)}


def refine_fleet_estimate(
    remaining_fleet: dict[str, int],
    calibration_actuals: dict[str, Any],
    *,
    prices: dict[str, tuple[float, float]] = MODEL_PRICES_PER_MTOK,
) -> dict[str, Any]:
    """Refine a mixed-fleet cost estimate from calibration-batch actuals.

    Calibration probes are haiku-only (see plan: a constant probe model
    keeps escalation scores comparable). This function assumes the measured
    per-agent token *averages* are model-independent — every model's output
    is schema-capped to the same one-or-two-sentence shape (R5), so a
    haiku-measured average is treated as a stand-in for what any model in
    `remaining_fleet` would use — and applies each model's own `prices` rate
    to that shared average. `calibration_actuals` is the same shape as
    `refine_estimate` takes: ``{"agents": int, "input_tokens": int,
    "output_tokens": int}``. Raises `ValueError` if the calibration batch
    reported zero agents.
    """
    measured_agents = calibration_actuals["agents"]
    if measured_agents <= 0:
        raise ValueError("calibration_actuals['agents'] must be > 0 to derive a per-agent average")

    avg_in = calibration_actuals["input_tokens"] / measured_agents
    avg_out = calibration_actuals["output_tokens"] / measured_agents

    return estimate_fleet_cost(
        remaining_fleet,
        tokens_in_per_agent=avg_in,
        tokens_out_per_agent=avg_out,
        prices=prices,
    )


# --- CLI ----------------------------------------------------------------------
# SKILL.md shells out to these subcommands rather than doing the arithmetic
# in prose (KTD9). Each prints its result as JSON to stdout.
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stage 2 cost guardrails: request classification, the "
        "per-run agent ledger, and the cost/quota estimate."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gate = sub.add_parser("gate", help="Classify a requested swarm size (R8/R10/R11).")
    gate.add_argument("size", type=int)
    gate.add_argument("--default-size", type=int, default=DEFAULT_RUN_SIZE)
    gate.add_argument("--confirm-threshold", type=int, default=DEFAULT_CONFIRM_THRESHOLD)
    gate.add_argument("--hard-ceiling", type=int, default=DEFAULT_HARD_CEILING)

    check_p = sub.add_parser("check", help="Preview a ledger spend without committing it.")
    check_p.add_argument("run_dir")
    check_p.add_argument("n", type=int, nargs="?", default=1)
    check_p.add_argument("--hard-ceiling", type=int, default=DEFAULT_HARD_CEILING)
    check_p.add_argument("--stage")

    spend_p = sub.add_parser("spend", help="Commit a ledger spend (R11).")
    spend_p.add_argument("run_dir")
    spend_p.add_argument("n", type=int, nargs="?", default=1)
    spend_p.add_argument("--hard-ceiling", type=int, default=DEFAULT_HARD_CEILING)
    spend_p.add_argument("--stage")

    estimate_p = sub.add_parser("estimate", help="Pre-run cost/quota estimate (R9).")
    estimate_p.add_argument("agents", type=int)
    estimate_p.add_argument("--tokens-in-per-agent", type=float, default=DEFAULT_TOKENS_IN_PER_AGENT)
    estimate_p.add_argument("--tokens-out-per-agent", type=float, default=DEFAULT_TOKENS_OUT_PER_AGENT)
    estimate_p.add_argument("--price-per-mtok-in", type=float, default=DEFAULT_PRICE_PER_MTOK_IN)
    estimate_p.add_argument("--price-per-mtok-out", type=float, default=DEFAULT_PRICE_PER_MTOK_OUT)

    refine_p = sub.add_parser(
        "refine", help="Refine the cost estimate from calibration-batch actuals."
    )
    refine_p.add_argument("remaining_agents", type=int)
    refine_p.add_argument("calibration_agents", type=int)
    refine_p.add_argument("calibration_input_tokens", type=float)
    refine_p.add_argument("calibration_output_tokens", type=float)
    refine_p.add_argument("--price-per-mtok-in", type=float, default=DEFAULT_PRICE_PER_MTOK_IN)
    refine_p.add_argument("--price-per-mtok-out", type=float, default=DEFAULT_PRICE_PER_MTOK_OUT)

    tier_p = sub.add_parser(
        "tier", help="Resolve a size-tier spec (alias or number) into fleet/gate/estimate."
    )
    tier_p.add_argument("spec", help="s|small|m|medium|l|large|xl|huge, or a raw agent count")
    tier_p.add_argument("--tokens-in-per-agent", type=float, default=DEFAULT_TOKENS_IN_PER_AGENT)
    tier_p.add_argument("--tokens-out-per-agent", type=float, default=DEFAULT_TOKENS_OUT_PER_AGENT)
    tier_p.add_argument("--confirm-threshold", type=int, default=DEFAULT_CONFIRM_THRESHOLD)
    tier_p.add_argument("--hard-ceiling", type=int, default=DEFAULT_HARD_CEILING)

    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "gate":
        result: Any = classify_request(
            args.size,
            default_size=args.default_size,
            confirm_threshold=args.confirm_threshold,
            hard_ceiling=args.hard_ceiling,
        )
    elif args.command == "check":
        result = check(args.run_dir, args.n, hard_ceiling=args.hard_ceiling, stage=args.stage)
    elif args.command == "spend":
        result = spend(args.run_dir, args.n, hard_ceiling=args.hard_ceiling, stage=args.stage)
    elif args.command == "estimate":
        result = estimate_cost(
            args.agents,
            tokens_in_per_agent=args.tokens_in_per_agent,
            tokens_out_per_agent=args.tokens_out_per_agent,
            price_per_mtok_in=args.price_per_mtok_in,
            price_per_mtok_out=args.price_per_mtok_out,
        )
    elif args.command == "refine":
        result = refine_estimate(
            args.remaining_agents,
            {
                "agents": args.calibration_agents,
                "input_tokens": args.calibration_input_tokens,
                "output_tokens": args.calibration_output_tokens,
            },
            price_per_mtok_in=args.price_per_mtok_in,
            price_per_mtok_out=args.price_per_mtok_out,
        )
    elif args.command == "tier":
        resolution = resolve_tier(args.spec)
        gate = classify_request(
            resolution.total,
            confirm_threshold=args.confirm_threshold,
            hard_ceiling=args.hard_ceiling,
        )
        result = {
            "tier": resolution.tier,
            "fleet": resolution.fleet,
            "total": resolution.total,
            "model_sequence": model_sequence(resolution.fleet),
            "gate": dataclasses.asdict(gate),
            "estimate": estimate_fleet_cost(
                resolution.fleet,
                tokens_in_per_agent=args.tokens_in_per_agent,
                tokens_out_per_agent=args.tokens_out_per_agent,
            ),
        }
    else:  # pragma: no cover - argparse `required=True` prevents this
        parser.error("unknown command")
        return 2

    payload = dataclasses.asdict(result) if dataclasses.is_dataclass(result) else result
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
