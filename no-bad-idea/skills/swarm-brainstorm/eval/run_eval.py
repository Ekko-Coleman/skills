"""Stage: offline evaluation layer (U9) — semantic entropy + multi-agent
judge, scored against the MacGyver dataset (R22-R26).

Reads a completed run's ``ideas.json`` and ``outliers.json`` (U2/U4's output
schemas — this unit depends only on those, not on the hot path) and writes
``eval.json`` back into the same run directory (see SKILL.md's "Offline
evaluation hand-off"). Never imported by, or importing, ``scripts/filter.py``
(R26) — see ``eval/tests/test_run_eval.py::test_filter_py_does_not_import_eval``.

Two measurement-validity invariants from KTD11 are load-bearing here, not
optional polish:

1. **Sample-count-matched baseline.** The single-prompt baseline is drawn
   with K = the swarm's *returned* idea count (or, if a sampler cannot
   produce exactly K, entropy is normalized so the comparison is not
   1-vs-N by construction). See `compare_swarm_vs_baseline`.
2. **Health telemetry on every outcome.** `run_eval` always attaches
   scheduled/returned/rejection/retry telemetry to `eval.json`, so a weak
   quantitative result next to degraded telemetry reads as inconclusive,
   not as a premise null. See `run_eval`'s `verdict` field.

**Why the entropy math here is a reimplementation, not an import of
creativity-eval's `src/helper_funcs.py`:** that module transitively imports
`src.data` (which performs a live network fetch at import time — see
`datasets.py`'s docstring) and `src.openai_funcs` (which constructs an
OpenAI client at import time). Importing it anywhere in this project's
default path — even just to reuse a two-line entropy formula — would mean
merely *loading* this module makes a network call. `_shannon_entropy` below
is therefore our own implementation of the kit's Eq. 3
(`calculate_SE_simple`): Shannon entropy over a semantic class-probability
distribution, ``-sum(p * log(p) for p in class_probs)``.

**Why entropy is computed over entailment-clustered classes, not raw
token-generation probabilities:** creativity-eval's Semantic Entropy is
designed for *n candidate continuations of one generation step*, weighted by
their real per-token decoding probabilities. Our swarm ideas are independent
one-liners from separate agent calls with no exposed token probabilities, so
we adapt the metric (this adaptation is called out as a named risk in the
plan): cluster ideas into semantic-equivalence classes via bidirectional
entailment (paper's clustering step, unchanged), then take each class's
*share of items* as its probability (uniform per-item weight, since we have
no better-founded weighting) rather than a token-logprob-derived one. This
is a reasonable stand-in, not the kit's exact designed use.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Iterable

EntailmentFn = Callable[[str, str], bool]
BaselineSampler = Callable[[int], list[str]]

# A tiny, deliberately crude set of English function words used only as a
# coherence *proxy* (see `_function_word_ratio`) — NOT a linguistic model,
# and NOT the production-path lexical gate (that is scripts/filter.py's
# wordfreq/OOV gate, which this module must stay decoupled from per R26 /
# KTD5). Genuine word-salad strung-together nouns tend to have near-zero
# function words; ordinary English sentences do not.
_FUNCTION_WORDS = {
    "a", "an", "the", "to", "of", "in", "on", "with", "and", "or", "for",
    "by", "from", "as", "that", "this", "can", "will", "into", "your",
    "you", "it", "its", "is", "are", "be", "then", "so", "using", "use",
    "at", "up", "out", "if", "not", "than",
}


# --- Semantic entropy --------------------------------------------------
def _shannon_entropy(class_probs: Iterable[float]) -> float:
    """Shannon entropy over a (not necessarily normalized) probability list.

    Reimplementation of creativity-eval's `helper_funcs.calculate_SE_simple`
    (paper Eq. 3) — see module docstring for why this is not imported.
    """
    entropy = 0.0
    for p in class_probs:
        if p > 0:
            entropy -= p * math.log(p)
    return entropy


def _union_find_clusters(n: int, entails: Callable[[int, int], bool]) -> list[list[int]]:
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(n):
        for j in range(i + 1, n):
            if entails(i, j):
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def cluster_by_entailment(items: list[str], entailment_fn: EntailmentFn) -> list[list[int]]:
    """Group ``items`` into semantic-equivalence classes.

    Two items are unioned into the same class when ``entailment_fn(a, b)``
    reports bidirectional entailment (mirrors the paper's clustering step;
    `entailment_fn` is the injectable seam standing in for
    creativity-eval's DeBERTa-NLI or GPT-4o entailment backends — see
    `default_entailment_fn` below). Returns a list of index-groups.
    """
    n = len(items)
    if n == 0:
        return []
    return _union_find_clusters(n, lambda i, j: entailment_fn(items[i], items[j]))


def semantic_entropy(items: list[str], entailment_fn: EntailmentFn) -> dict[str, Any]:
    """Compute Semantic Entropy over ``items`` (R23).

    Returns raw entropy, the sample-size-normalized entropy (``entropy /
    log(n)``, 0 when n<2), the cluster count, and cluster sizes — the
    normalized form is what KTD11(a)'s sample-count mismatch fallback
    compares on.
    """
    n = len(items)
    if n == 0:
        return {"n": 0, "entropy": 0.0, "normalized_entropy": 0.0, "num_clusters": 0, "cluster_sizes": []}
    clusters = cluster_by_entailment(items, entailment_fn)
    sizes = [len(c) for c in clusters]
    class_probs = [size / n for size in sizes]
    entropy = _shannon_entropy(class_probs)
    normalized = entropy / math.log(n) if n > 1 else 0.0
    return {
        "n": n,
        "entropy": entropy,
        "normalized_entropy": normalized,
        "num_clusters": len(clusters),
        "cluster_sizes": sorted(sizes, reverse=True),
    }


def default_entailment_fn(a: str, b: str) -> bool:
    """Placeholder entailment backend — NOT a real NLI model.

    creativity-eval genuinely supports two real backends for this exact
    role (confirmed from the kit, not assumed): DeBERTa-NLI
    (`src/dabertaMNLI.py::get_entailment_nli`, hardcoded to CUDA — would
    need a `device` patch to run on non-GPU hardware) or GPT-4o
    (`src/openai_funcs.py::get_entailment_openai`, matching the kit's own
    `entailment:gpt4|deberta` CLI toggle in `export_data.py`). Neither is
    wired here by default (heavy/GPU/network deps must stay in `eval/`, not
    be imported eagerly — see `datasets.py` and `judge.py` docstrings for
    why even importing the kit's modules has import-time side effects).
    This fallback does exact-text equality only, which is deliberately
    useless for real scoring; callers should always pass a real
    ``entailment_fn`` for anything beyond a wiring smoke test.
    """
    return a.strip().lower() == b.strip().lower()


# --- Coherence proxy (KTD11(d): does entropy distinguish noise?) ----------
def _function_word_ratio(text: str) -> float:
    words = [w.strip(".,!?;:").lower() for w in text.split()]
    words = [w for w in words if w]
    if not words:
        return 0.0
    hits = sum(1 for w in words if w in _FUNCTION_WORDS)
    return hits / len(words)


def coherence_signal(items: list[str]) -> float:
    """Mean function-word ratio across ``items`` — a cheap, deliberately
    crude proxy for "reads like an English sentence" vs. "strung-together
    nouns" (word-salad). NOT a coherence/fluency model and NOT a substitute
    for scripts/filter.py's production wordfreq/OOV gate, which this module
    must stay decoupled from (R26/KTD5). Used only to flag when a high
    entropy reading might be scattered noise rather than genuine diversity.
    """
    if not items:
        return 0.0
    return sum(_function_word_ratio(item) for item in items) / len(items)


DEFAULT_COHERENCE_FLOOR = 0.08


def entropy_reliable(items: list[str], *, coherence_floor: float = DEFAULT_COHERENCE_FLOOR) -> dict[str, Any]:
    """Decide whether a Semantic Entropy reading on ``items`` should be
    trusted, or whether it might just be scattered incoherent noise
    (KTD11(d)).

    Semantic entailment clustering alone cannot make this distinction:
    word-salad items typically fail to entail each other for the same
    reason genuinely diverse ideas do (neither shares meaning with the
    others), so both score high entropy. This function adds the coherence
    proxy as a second signal; when it is low, entropy is flagged
    unreliable and the caller should fall back to the judge's realism
    scores instead of trusting the entropy number (KTD11(d) explicitly
    permits this fallback rather than requiring the metric to solve
    inherently-hard incoherence detection).
    """
    signal = coherence_signal(items)
    reliable = signal >= coherence_floor
    return {
        "reliable": reliable,
        "coherence_signal": signal,
        "coherence_floor": coherence_floor,
        "fallback_to_judge_realism": not reliable,
    }


# --- Sample-count-matched baseline (KTD11(a)) -----------------------------
def draw_baseline(sampler: BaselineSampler, k: int) -> list[str]:
    """Draw K independent single-prompt baseline samples.

    ``sampler(k)`` is expected to return exactly ``k`` items; if it returns
    fewer or more (e.g. an exhausted or misconfigured sampler), that is
    surfaced by the caller via `compare_swarm_vs_baseline`'s
    ``sample_matched`` flag rather than silently accepted.
    """
    return list(sampler(k))


def compare_swarm_vs_baseline(
    swarm_items: list[str],
    baseline_sampler: BaselineSampler,
    entailment_fn: EntailmentFn,
) -> dict[str, Any]:
    """The AE5/KTD11(a) load-bearing comparison: baseline drawn at
    K = swarm's returned count, so the head-to-head measures per-sample
    diversity, not sample count.

    If the sampler cannot honor K exactly, both entropies are compared on
    their *normalized* form (entropy / log(n)) instead of raw entropy, and
    ``sample_matched`` is set to False so a downstream reader knows the
    comparison leaned on normalization rather than true count-matching.
    """
    k = len(swarm_items)
    baseline_items = draw_baseline(baseline_sampler, k)

    swarm_se = semantic_entropy(swarm_items, entailment_fn)
    baseline_se = semantic_entropy(baseline_items, entailment_fn)

    sample_matched = swarm_se["n"] == baseline_se["n"]
    if sample_matched:
        swarm_value = swarm_se["entropy"]
        baseline_value = baseline_se["entropy"]
        metric_used = "entropy"
    else:
        swarm_value = swarm_se["normalized_entropy"]
        baseline_value = baseline_se["normalized_entropy"]
        metric_used = "normalized_entropy"

    return {
        "swarm": swarm_se,
        "baseline": baseline_se,
        "sample_matched": sample_matched,
        "metric_used": metric_used,
        "swarm_exceeds_baseline": swarm_value > baseline_value,
        "delta": swarm_value - baseline_value,
    }


# --- Health telemetry (KTD11(c)) ------------------------------------------
def build_health_telemetry(
    *,
    scheduled: int,
    returned: int,
    schema_rejections: int = 0,
    retries: int = 0,
    latency_ms: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Assemble the yield/health telemetry block attached to every
    `eval.json` outcome (KTD11(c)/AE6), regardless of whether the run
    "succeeded" — a weak quantitative result next to degraded telemetry
    must read as inconclusive, not a premise null.
    """
    yield_ratio = (returned / scheduled) if scheduled else 0.0
    return {
        "scheduled": scheduled,
        "returned": returned,
        "yield_ratio": yield_ratio,
        "schema_rejections": schema_rejections,
        "retries": retries,
        "latency_ms": latency_ms or {},
    }


DEFAULT_YIELD_FLOOR = 0.7
DEFAULT_REJECTION_CEILING = 3


def telemetry_degraded(
    telemetry: dict[str, Any],
    *,
    yield_floor: float = DEFAULT_YIELD_FLOOR,
    rejection_ceiling: int = DEFAULT_REJECTION_CEILING,
) -> bool:
    """Whether health telemetry is degraded enough that a result should be
    read as inconclusive rather than a clean premise signal (KTD11(c)).
    """
    if telemetry.get("scheduled", 0) == 0:
        return True
    if telemetry["yield_ratio"] < yield_floor:
        return True
    if telemetry.get("schema_rejections", 0) > rejection_ceiling:
        return True
    return False


# --- Top-level orchestration ------------------------------------------
def run_eval(
    *,
    problem: str,
    ideas: list[str],
    outliers: list[dict[str, Any]],
    baseline_sampler: BaselineSampler,
    entailment_fn: EntailmentFn,
    judge_fn: Callable[[str, list[dict[str, Any]]], dict[str, Any]],
    health_telemetry: dict[str, Any],
    coherence_floor: float = DEFAULT_COHERENCE_FLOOR,
) -> dict[str, Any]:
    """Score one run: Semantic Entropy vs. a sample-count-matched baseline
    (R23, KTD11(a)) plus the multi-agent judge over synthesized outliers
    (R24), always carrying health telemetry (KTD11(c)) and an
    entropy-reliability check (KTD11(d)).

    ``judge_fn`` is expected to be `judge.judge_outliers` bound to a
    problem-independent ``call_fn`` (i.e. ``lambda problem, outliers:
    judge.judge_outliers(problem, outliers, call_fn=...)``), kept as an
    injectable seam so tests never make real LLM calls.

    Returns the full payload written to ``eval.json``.
    """
    comparison = compare_swarm_vs_baseline(ideas, baseline_sampler, entailment_fn)
    reliability = entropy_reliable(ideas, coherence_floor=coherence_floor)
    judge_result = judge_fn(problem, outliers)

    degraded = telemetry_degraded(health_telemetry)

    if degraded:
        verdict = "inconclusive"
    elif not reliability["reliable"]:
        # Entropy can't be trusted for this corpus (KTD11(d)); the
        # quantitative verdict leans on the judge's realism scores instead.
        verdict = "provisional_via_judge_realism"
    elif comparison["swarm_exceeds_baseline"]:
        verdict = "provisional_swarm_favored"
    else:
        verdict = "provisional_baseline_favored"

    return {
        "problem": problem,
        "diversity": comparison,
        "entropy_reliability": reliability,
        "judge": judge_result,
        "health_telemetry": health_telemetry,
        "verdict": verdict,
    }


# --- CLI --------------------------------------------------------------
def _load_run_dir(run_dir: str) -> tuple[list[str], list[dict[str, Any]], dict[str, Any]]:
    import json
    from pathlib import Path

    base = Path(run_dir)
    ideas_data = json.loads((base / "ideas.json").read_text())
    outliers_data = json.loads((base / "outliers.json").read_text())

    idea_texts = [item["text"] for item in ideas_data.get("ideas", []) if "text" in item]
    outliers = outliers_data.get("outliers", [])
    telemetry = build_health_telemetry(
        scheduled=ideas_data.get("scheduled", len(idea_texts)),
        returned=ideas_data.get("returned", len(idea_texts)),
    )
    return idea_texts, outliers, telemetry


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    import sys
    from pathlib import Path

    import datasets as macgyver_datasets
    import judge as judge_module

    parser = argparse.ArgumentParser(description="U9 offline evaluation layer (creativity-eval integration).")
    parser.add_argument("--run-dir", required=True, help="run directory with ideas.json/outliers.json; eval.json is written here")
    parser.add_argument("--macgyver-id", default=None, help="vendored MacGyver problem id to score against (default: first vendored problem)")
    args = parser.parse_args(list(argv) if argv is not None else None)

    problems = macgyver_datasets.load_problems()
    problem = (
        macgyver_datasets.get_problem(args.macgyver_id) if args.macgyver_id else problems[0]
    )

    idea_texts, outliers, telemetry = _load_run_dir(args.run_dir)

    def baseline_sampler(k: int) -> list[str]:
        # A real run needs an actual single-prompt-baseline generator here
        # (e.g. k independent Opus/Haiku completions of the same MacGyver
        # prompt). No live model call is wired by default; see judge.py's
        # _default_call_fn docstring for the same "inject your own backend"
        # pattern.
        raise RuntimeError(
            "run_eval CLI has no default baseline sampler wired. Provide one "
            "via the library API (run_eval(...)) for a real run; this CLI "
            "entry point is a thin wrapper intended for scripted/manual use "
            "once a sampler and judge backend are supplied."
        )

    def judge_fn(problem_text: str, outlier_list: list[dict[str, Any]]) -> dict[str, Any]:
        return judge_module.judge_outliers(problem_text, outlier_list)

    result = run_eval(
        problem=problem.problem,
        ideas=idea_texts,
        outliers=outliers,
        baseline_sampler=baseline_sampler,
        entailment_fn=default_entailment_fn,
        judge_fn=judge_fn,
        health_telemetry=telemetry,
    )

    out_path = Path(args.run_dir) / "eval.json"
    out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(f"run_eval.py: wrote {out_path} (verdict={result['verdict']})")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
