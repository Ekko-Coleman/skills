"""Stage 4 filter engine — the gating component of the swarm experiment.

Reads a swarm's ``ideas.json`` and produces two files:

- ``baseline.json`` — the consensus clusters (conventional-wisdom side),
  with counts. Carries a ``"no_consensus"`` marker when no cluster met the
  consensus threshold — the *degenerate baseline* case, distinct from the
  blob case below.
- ``outliers.json`` — the top-N most-isolated, well-formed one-offs, with
  per-idea provenance (persona_id/constraint_id) preserved unchanged from
  ``ideas.json``. An empty list with status ``"no_outliers"`` is the explicit
  blob sentinel — distinct from an error.
- ``filter_detail.json`` — always written; one row per *raw* idea (input
  order) recording its disposition (consensus/outlier/gated/
  isolated_below_topn/duplicate), its dedup/cluster placement, and whatever
  scores the pipeline computed for it. Feeds the HTML report's data grid.

Pipeline (all embedding-free by default, per KTD3/R13-R16):

1. Load ideas (``{ideas: [{text, persona_id, constraint_id}], scheduled,
   returned}``).
2. Collapse near-duplicates by *exact* pairwise char-n-gram TF-IDF cosine
   similarity (threshold ~0.75). Each surviving representative keeps a weight
   equal to the size of its duplicate group, so paraphrase spam cannot inflate
   the idea count and consensus mass is preserved.
3. Cluster the survivors (agglomerative on cosine distance, or HDBSCAN as an
   alternate density mode). A cluster whose total weight >= consensus-min is a
   consensus cluster → baseline. Everything else is an isolated candidate.
4. Gate candidates with a wordfreq / OOV-ratio / length-floor check to drop
   typos and word-salad *before* ranking (rarity != novelty).
5. Rank survivors of the gate by isolation, with lexical surprisal as a
   *secondary* feature only, and emit the top-N.

The clustering/similarity vocabulary is pruned (``min_df=2``); rarity/surprisal
is computed on an *unpruned* tokenization so a genuinely novel single word is
not thrown away before it can be scored.

A ``--fallback-embeddings`` flag swaps char-TF-IDF for a local
sentence-transformer. It is OFF by default, not exercised on the hot path, and
kept behind a lazy import so sentence-transformers is not a hard dependency.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

import stats

# --- Tunable defaults ------------------------------------------------------
# These are config, not hardcoded law. The plan (Open Questions) defers final
# tuning to the U10 held-out real-data checkpoint; these values are chosen to
# be correct on synthetic fixtures.
DEFAULT_TOP_N = 30
DEFAULT_DEDUP_THRESHOLD = 0.75
DEFAULT_CLUSTER_DISTANCE_THRESHOLD = 0.70  # cosine distance cut for agglomerative
DEFAULT_CONSENSUS_MIN_COUNT = 3  # total idea weight for a cluster to be "consensus"
DEFAULT_HDBSCAN_MIN_CLUSTER_SIZE = 2

# min_df=2 (KTD3) prunes hapax n-grams as noise, but only helps once the corpus
# is large enough that shared *distinctive* fragments survive the prune. On a
# tiny set it keeps only common English fragments ("the", spaces) and makes
# every doc look spuriously similar, so below this floor we vectorize unpruned.
MIN_DF_CORPUS_FLOOR = 12

# Lexical gate defaults (suppress typos / keyboard-mash / word-salad).
DEFAULT_MIN_TOKENS = 3          # ideas shorter than this in real words are gated
DEFAULT_OOV_ZIPF_FLOOR = 1.0    # a token with zipf < this counts as out-of-vocabulary
DEFAULT_MAX_OOV_RATIO = 0.5     # gate ideas whose OOV token fraction exceeds this

# Weight of lexical surprisal in the ranking. Kept small so isolation dominates
# (surprisal is explicitly a SECONDARY feature per KTD3).
DEFAULT_SURPRISAL_WEIGHT = 0.15

_TOKEN_RE = re.compile(r"[a-zA-Z]+")


# --- Data structures -------------------------------------------------------
@dataclass
class Idea:
    text: str
    persona_id: Any = None
    constraint_id: Any = None
    model: Any = None  # None when the source record carries no provenance;
    # aggregation sites treat that as "unknown" (see `_model_of`/`_model_counts`).


@dataclass
class Survivor:
    """A near-duplicate group representative."""

    idea: Idea
    weight: int  # number of raw ideas collapsed into this representative
    index: int   # position in the survivor list
    member_indices: list[int] = field(default_factory=list)
    # Raw-idea indices (into the original `ideas` list passed to
    # `filter_ideas`) collapsed into this survivor, representative first.
    # Invariant: weight == len(member_indices).


@dataclass
class FilterResult:
    baseline: dict = field(default_factory=dict)
    outliers: dict = field(default_factory=dict)
    detail: list = field(default_factory=list)  # filter_detail.json rows


# --- IO --------------------------------------------------------------------
def load_ideas(path: Path) -> list[Idea]:
    data = json.loads(Path(path).read_text())
    raw = data.get("ideas", []) if isinstance(data, dict) else []
    ideas: list[Idea] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if text is None:
            continue
        ideas.append(
            Idea(
                text=str(text),
                persona_id=item.get("persona_id"),
                constraint_id=item.get("constraint_id"),
                model=item.get("model"),
            )
        )
    return ideas


def _write_json(path: Path, payload: dict) -> None:
    Path(path).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def _model_of(idea: Idea) -> str:
    """Provenance model for one idea, defaulting missing model to "unknown"."""
    return idea.model if idea.model else "unknown"


def _model_counts(ideas: list[Idea], indices: Iterable[int]) -> dict[str, int]:
    """Count models (missing -> "unknown") over raw-idea ``indices``.

    Iterates ``indices`` in the given order so the resulting dict's key
    insertion order — and therefore its JSON serialization — is deterministic
    for a given input.
    """
    counts: dict[str, int] = {}
    for i in indices:
        model = _model_of(ideas[i])
        counts[model] = counts.get(model, 0) + 1
    return counts


# --- Vectorization (with the isolated embeddings fallback) -----------------
def _vectorize(texts: list[str], *, use_embeddings: bool):
    """Return a matrix (sparse TF-IDF or dense embeddings) for ``texts``.

    Tries pruned char-TF-IDF (``min_df=2``); on an empty vocabulary (tiny
    corpus) falls back to ``min_df=1`` so the pipeline never crashes on small
    inputs. When ``use_embeddings`` is set, delegates to the isolated
    ``_embed`` path instead.
    """
    if use_embeddings:
        return _embed(texts)
    effective_min_df = stats.DEFAULT_MIN_DF if len(texts) >= MIN_DF_CORPUS_FLOOR else 1
    try:
        matrix, _ = stats.char_tfidf(texts, min_df=effective_min_df)
    except ValueError:
        matrix, _ = stats.char_tfidf(texts, min_df=1)
    return matrix


def similarity_for(texts: list[str], *, use_embeddings: bool) -> np.ndarray:
    """Robust exact pairwise similarity for ``texts``.

    Wraps vectorization so no corpus can crash the pipeline: a lone text is
    trivially self-similar, and content that cannot be vectorized at all (e.g.
    punctuation-only or empty strings, even after the ``min_df=1`` fallback) is
    treated as mutually dissimilar (identity matrix) rather than raising.
    """
    n = len(texts)
    if n == 0:
        return np.zeros((0, 0), dtype=float)
    if n == 1:
        return np.ones((1, 1), dtype=float)
    try:
        matrix = _vectorize(texts, use_embeddings=use_embeddings)
        return stats.pairwise_similarity(matrix)
    except ValueError:
        return np.eye(n, dtype=float)


def _embed(texts: list[str]):
    """Optional local sentence-transformer embeddings (``--fallback-embeddings``).

    Isolated behind a lazy import so sentence-transformers is NOT a hard
    dependency and this code never runs on the default hot path. Tests
    monkeypatch this function to avoid downloading a model.
    """
    try:
        from sentence_transformers import SentenceTransformer  # noqa: F401
    except ImportError as exc:  # pragma: no cover - exercised only without the dep
        raise RuntimeError(
            "--fallback-embeddings requires sentence-transformers; install it "
            "(see requirements.txt) or run without the flag to use the default "
            "embedding-free lexical stack."
        ) from exc
    model = SentenceTransformer("all-MiniLM-L6-v2")
    return np.asarray(model.encode(list(texts), normalize_embeddings=True))


# --- Near-duplicate collapse ----------------------------------------------
def collapse_duplicates(
    ideas: list[Idea], similarity: np.ndarray, threshold: float
) -> list[Survivor]:
    """Greedy union of ideas with pairwise similarity >= ``threshold``.

    The first idea encountered in a duplicate group becomes the representative;
    later near-duplicates fold into it and only bump its weight. Order-stable so
    output is deterministic.
    """
    n = len(ideas)
    claimed = [False] * n
    survivors: list[Survivor] = []
    for i in range(n):
        if claimed[i]:
            continue
        claimed[i] = True
        member_indices = [i]
        for j in range(i + 1, n):
            if not claimed[j] and similarity[i, j] >= threshold:
                claimed[j] = True
                member_indices.append(j)
        survivors.append(
            Survivor(
                idea=ideas[i],
                weight=len(member_indices),
                index=len(survivors),
                member_indices=member_indices,
            )
        )
    return survivors


# --- Clustering ------------------------------------------------------------
def cluster_survivors(
    similarity: np.ndarray,
    *,
    mode: str,
    distance_threshold: float,
    hdbscan_min_cluster_size: int,
) -> np.ndarray:
    """Assign a cluster label to each survivor.

    Returns an integer label array. In HDBSCAN mode, ``-1`` marks noise points
    (which become isolated candidates). Requires >= 2 survivors; callers handle
    the smaller cases before calling.
    """
    distance = 1.0 - similarity
    np.clip(distance, 0.0, None, out=distance)
    np.fill_diagonal(distance, 0.0)
    # Symmetrize to kill floating-point asymmetry that precomputed metrics reject.
    distance = (distance + distance.T) / 2.0

    if mode == "hdbscan":
        from sklearn.cluster import HDBSCAN

        model = HDBSCAN(
            min_cluster_size=max(2, hdbscan_min_cluster_size),
            metric="precomputed",
        )
        return model.fit_predict(distance.astype(np.float64))

    from sklearn.cluster import AgglomerativeClustering

    model = AgglomerativeClustering(
        n_clusters=None,
        metric="precomputed",
        linkage="average",
        distance_threshold=distance_threshold,
    )
    return model.fit_predict(distance)


# --- Lexical gate + surprisal ---------------------------------------------
def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text)]


def gate_and_surprisal(
    text: str,
    *,
    min_tokens: int,
    oov_zipf_floor: float,
    max_oov_ratio: float,
) -> tuple[bool, float]:
    """Return ``(passes_gate, surprisal)`` for one idea.

    The gate suppresses typos / keyboard-mash / word-salad *before* ranking so
    that raw rarity does not float noise to the top (KTD3: rarity != novelty):

    - length floor: fewer than ``min_tokens`` real word tokens → gated.
    - OOV ratio: if more than ``max_oov_ratio`` of tokens are unknown to
      wordfreq (zipf < ``oov_zipf_floor``) → gated. Keyboard-mash and
      misspellings are OOV; well-formed common-word ideas are not.

    Surprisal is the mean lexical rarity over the *unpruned* tokenization
    (``max_zipf - zipf`` per token). Used only as a secondary ranking feature.
    """
    from wordfreq import zipf_frequency

    tokens = _tokenize(text)
    if len(tokens) < min_tokens:
        return False, 0.0

    zipfs = [zipf_frequency(tok, "en") for tok in tokens]
    oov = sum(1 for z in zipfs if z < oov_zipf_floor)
    oov_ratio = oov / len(tokens)
    if oov_ratio > max_oov_ratio:
        return False, 0.0

    # Zipf ranges ~0 (unknown) to ~8 (extremely common). Surprisal rises for
    # rarer real words; unknown tokens are excluded so gibberish that squeaked
    # under the OOV ratio does not dominate the score.
    known = [z for z in zipfs if z >= oov_zipf_floor]
    if not known:
        return True, 0.0
    surprisal = float(np.mean([8.0 - z for z in known]))
    return True, surprisal


# --- Core filter -----------------------------------------------------------
def filter_ideas(
    ideas: list[Idea],
    *,
    top_n: int = DEFAULT_TOP_N,
    dedup_threshold: float = DEFAULT_DEDUP_THRESHOLD,
    cluster_distance_threshold: float = DEFAULT_CLUSTER_DISTANCE_THRESHOLD,
    consensus_min_count: int = DEFAULT_CONSENSUS_MIN_COUNT,
    cluster_mode: str = "agglomerative",
    hdbscan_min_cluster_size: int = DEFAULT_HDBSCAN_MIN_CLUSTER_SIZE,
    min_tokens: int = DEFAULT_MIN_TOKENS,
    oov_zipf_floor: float = DEFAULT_OOV_ZIPF_FLOOR,
    max_oov_ratio: float = DEFAULT_MAX_OOV_RATIO,
    surprisal_weight: float = DEFAULT_SURPRISAL_WEIGHT,
    use_embeddings: bool = False,
) -> FilterResult:
    """Run the full Stage 4 filter and return the two output payloads."""
    total_ideas = len(ideas)

    # --- Degenerate small-corpus fast paths -------------------------------
    if total_ideas == 0:
        return FilterResult(
            baseline=_baseline_payload([], total_ideas=0, survivors=0, collapsed=0),
            outliers=_outliers_payload([], top_n=top_n, candidates=0, gated=0),
            detail=[],
        )

    # Exact similarity over the whole corpus for near-duplicate collapse.
    raw_similarity = similarity_for(
        [idea.text for idea in ideas], use_embeddings=use_embeddings
    )

    survivors = collapse_duplicates(ideas, raw_similarity, dedup_threshold)
    collapsed = total_ideas - len(survivors)

    # Re-derive similarity on the survivors so clustering/isolation operate on
    # the deduped set (the raw matrix included duplicate rows that would
    # distort isolation).
    survivor_texts = [s.idea.text for s in survivors]
    similarity = similarity_for(survivor_texts, use_embeddings=use_embeddings)

    isolation = stats.isolation_scores(similarity)

    # --- Cluster survivors ------------------------------------------------
    if len(survivors) >= 2:
        labels = cluster_survivors(
            similarity,
            mode=cluster_mode,
            distance_threshold=cluster_distance_threshold,
            hdbscan_min_cluster_size=hdbscan_min_cluster_size,
        )
    else:
        # Single survivor: its own singleton cluster.
        labels = np.array([0] * len(survivors))

    consensus_clusters, isolated_indices, survivor_cluster = _partition(
        survivors, labels, consensus_min_count, ideas
    )

    # --- Build baseline ---------------------------------------------------
    baseline = _baseline_payload(
        consensus_clusters,
        total_ideas=total_ideas,
        survivors=len(survivors),
        collapsed=collapsed,
    )

    # --- Rank isolated candidates into outliers ---------------------------
    candidates: list[dict] = []
    gated_out = 0
    gated_survivor_idxs: list[int] = []
    for idx in isolated_indices:
        survivor = survivors[idx]
        passes, surprisal = gate_and_surprisal(
            survivor.idea.text,
            min_tokens=min_tokens,
            oov_zipf_floor=oov_zipf_floor,
            max_oov_ratio=max_oov_ratio,
        )
        if not passes:
            gated_out += 1
            gated_survivor_idxs.append(idx)
            continue
        candidates.append(
            {
                "text": survivor.idea.text,
                "persona_id": survivor.idea.persona_id,
                "constraint_id": survivor.idea.constraint_id,
                "model": _model_of(survivor.idea),
                "models": _model_counts(ideas, survivor.member_indices),
                "agent_count": survivor.weight,
                "isolation": float(isolation[idx]),
                "surprisal": float(surprisal),
                "_survivor_idx": idx,
            }
        )

    ranked = _rank(candidates, surprisal_weight)
    top_ranked = ranked[:top_n]
    top_survivor_idxs = {c["_survivor_idx"] for c in top_ranked}
    candidate_by_survivor_idx = {c["_survivor_idx"]: c for c in ranked}

    outliers = _outliers_payload(
        [_strip_internal(c) for c in top_ranked],
        top_n=top_n,
        candidates=len(candidates),
        gated=gated_out,
    )

    detail = _build_detail_rows(
        ideas,
        survivors,
        survivor_cluster=survivor_cluster,
        gated_survivor_idxs=set(gated_survivor_idxs),
        candidate_by_survivor_idx=candidate_by_survivor_idx,
        top_survivor_idxs=top_survivor_idxs,
    )

    return FilterResult(baseline=baseline, outliers=outliers, detail=detail)


def _strip_internal(candidate: dict) -> dict:
    """Drop bookkeeping keys not meant for the on-disk outliers.json."""
    return {k: v for k, v in candidate.items() if not k.startswith("_")}


def _build_detail_rows(
    ideas: list[Idea],
    survivors: list[Survivor],
    *,
    survivor_cluster: dict[int, int],
    gated_survivor_idxs: set[int],
    candidate_by_survivor_idx: dict[int, dict],
    top_survivor_idxs: set[int],
) -> list[dict]:
    """Build one ``filter_detail.json`` row per raw idea, in input order.

    Every survivor is exactly one of: placed in a consensus cluster, gated
    out, or a ranked candidate (outlier or isolated_below_topn) — those three
    buckets partition ``survivors`` exhaustively. Non-representative members
    of a survivor's dedup group inherit "duplicate" disposition and null
    scores; scores are only populated for survivors that reached ranking.
    """
    rows: dict[int, dict] = {}
    for survivor in survivors:
        cluster_id = survivor_cluster.get(survivor.index)
        candidate = candidate_by_survivor_idx.get(survivor.index)

        if cluster_id is not None:
            rep_disposition = "consensus"
            isolation_v = surprisal_v = rank_score_v = None
        elif candidate is not None:
            rep_disposition = (
                "outlier" if survivor.index in top_survivor_idxs else "isolated_below_topn"
            )
            isolation_v = candidate["isolation"]
            surprisal_v = candidate["surprisal"]
            rank_score_v = candidate.get("rank_score")
        elif survivor.index in gated_survivor_idxs:
            rep_disposition = "gated"
            isolation_v = surprisal_v = rank_score_v = None
        else:  # pragma: no cover - defensive; buckets above are exhaustive
            raise AssertionError(f"survivor {survivor.index} has no disposition")

        rep_raw_idx = survivor.member_indices[0]
        for raw_idx in survivor.member_indices:
            idea = ideas[raw_idx]
            is_rep = raw_idx == rep_raw_idx
            rows[raw_idx] = {
                "index": raw_idx,
                "text": idea.text,
                "persona_id": idea.persona_id,
                "constraint_id": idea.constraint_id,
                "model": _model_of(idea),
                "survivor_index": survivor.index,
                "duplicate_of": None if is_rep else rep_raw_idx,
                "cluster_id": cluster_id,
                "disposition": rep_disposition if is_rep else "duplicate",
                "isolation": isolation_v if is_rep else None,
                "surprisal": surprisal_v if is_rep else None,
                "rank_score": rank_score_v if is_rep else None,
            }

    return [rows[i] for i in sorted(rows)]


def _partition(
    survivors: list[Survivor],
    labels: np.ndarray,
    consensus_min_count: int,
    ideas: list[Idea],
) -> tuple[list[dict], list[int], dict[int, int]]:
    """Split survivors into consensus clusters and isolated candidate indices.

    A cluster is "consensus" when its total idea weight (summed duplicate
    counts of members) reaches ``consensus_min_count``. HDBSCAN noise (label
    ``-1``) points are evaluated *individually*, not lumped together: a heavy
    dedup representative that HDBSCAN calls noise is still a dense collapsed
    group (that is *why* dedup collapsed it) and counts as consensus by weight;
    genuinely sparse noise points fall through to isolated candidates.

    Also returns ``survivor_cluster``: a ``{survivor.index: cluster_id}`` map
    covering only survivors placed in a consensus cluster — used by
    ``filter_ideas`` to build ``filter_detail.json`` rows.
    """
    groups: dict[int, list[int]] = {}
    noise: list[int] = []
    for i, label in enumerate(labels):
        li = int(label)
        if li == -1:
            noise.append(i)
        else:
            groups.setdefault(li, []).append(i)

    consensus_clusters: list[dict] = []
    isolated_indices: list[int] = []
    survivor_cluster: dict[int, int] = {}

    def handle(cluster_id: int, member_idxs: list[int]) -> None:
        total_weight = sum(survivors[i].weight for i in member_idxs)
        if total_weight >= consensus_min_count:
            rep_idx = max(member_idxs, key=lambda i: (survivors[i].weight, -i))
            raw_indices = [
                raw_idx for i in member_idxs for raw_idx in survivors[i].member_indices
            ]
            consensus_clusters.append(
                {
                    "cluster_id": cluster_id,
                    "count": int(total_weight),
                    "member_count": len(member_idxs),
                    "representative_text": survivors[rep_idx].idea.text,
                    "example_texts": [survivors[i].idea.text for i in member_idxs[:5]],
                    "models": _model_counts(ideas, raw_indices),
                }
            )
            for i in member_idxs:
                survivor_cluster[survivors[i].index] = cluster_id
        else:
            isolated_indices.extend(member_idxs)

    for label, member_idxs in groups.items():
        handle(label, member_idxs)
    # Each noise point is its own singleton group with a unique synthetic id.
    for k, i in enumerate(noise):
        handle(-1000 - k, [i])

    consensus_clusters.sort(key=lambda c: c["count"], reverse=True)
    isolated_indices.sort()
    return consensus_clusters, isolated_indices, survivor_cluster


def _rank(candidates: list[dict], surprisal_weight: float) -> list[dict]:
    """Rank candidates by isolation (primary) + surprisal (secondary).

    Both features are min-max normalized to [0,1] and combined as
    ``(1-w)*isolation + w*surprisal`` with a small ``w`` so isolation
    dominates. The isolation-dominated ``rank_score`` is written to each
    outlier and used for the descending sort.
    """
    if not candidates:
        return []

    isolations = np.array([c["isolation"] for c in candidates], dtype=float)
    surprisals = np.array([c["surprisal"] for c in candidates], dtype=float)
    iso_norm = _min_max(isolations)
    sur_norm = _min_max(surprisals)

    for i, cand in enumerate(candidates):
        cand["rank_score"] = float(
            (1.0 - surprisal_weight) * iso_norm[i] + surprisal_weight * sur_norm[i]
        )

    # Sort by rank_score desc, then isolation desc, then text for determinism.
    candidates.sort(key=lambda c: (-c["rank_score"], -c["isolation"], c["text"]))
    return candidates


def _min_max(values: np.ndarray) -> np.ndarray:
    if values.size == 0:
        return values
    lo, hi = float(values.min()), float(values.max())
    if hi - lo < 1e-12:
        return np.ones_like(values)
    return (values - lo) / (hi - lo)


# --- Payload builders ------------------------------------------------------
def _baseline_payload(
    clusters: list[dict], *, total_ideas: int, survivors: int, collapsed: int
) -> dict:
    return {
        # "ok" = at least one consensus cluster; "no_consensus" = the degenerate
        # baseline marker (distinct from the blob case, which lives in outliers).
        "status": "ok" if clusters else "no_consensus",
        "clusters": clusters,
        "cluster_count": len(clusters),
        "total_ideas": total_ideas,
        "survivors": survivors,
        "duplicates_collapsed": collapsed,
    }


def _outliers_payload(
    outliers: list[dict], *, top_n: int, candidates: int, gated: int
) -> dict:
    return {
        # "ok" = at least one outlier; "no_outliers" = the explicit blob
        # sentinel (an empty list), distinct from an error.
        "status": "ok" if outliers else "no_outliers",
        "outliers": outliers,
        "count": len(outliers),
        "top_n": top_n,
        "candidates_considered": candidates,
        "gated_out": gated,
    }


# --- CLI -------------------------------------------------------------------
def _resolve_paths(args: argparse.Namespace) -> tuple[Path, Path, Path, Path]:
    if args.run_dir:
        run_dir = Path(args.run_dir)
        return (
            Path(args.ideas) if args.ideas else run_dir / "ideas.json",
            Path(args.baseline) if args.baseline else run_dir / "baseline.json",
            Path(args.outliers) if args.outliers else run_dir / "outliers.json",
            Path(args.detail) if args.detail else run_dir / "filter_detail.json",
        )
    if not args.ideas:
        raise SystemExit("filter.py: either --run-dir or --ideas is required")
    ideas = Path(args.ideas)
    parent = ideas.parent
    return (
        ideas,
        Path(args.baseline) if args.baseline else parent / "baseline.json",
        Path(args.outliers) if args.outliers else parent / "outliers.json",
        Path(args.detail) if args.detail else parent / "filter_detail.json",
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Stage 4 embedding-free outlier filter.")
    parser.add_argument("--run-dir", help="run directory; reads ideas.json, writes baseline/outliers.json")
    parser.add_argument("--ideas", help="path to ideas.json (overrides run-dir default)")
    parser.add_argument("--baseline", help="path to write baseline.json")
    parser.add_argument("--outliers", help="path to write outliers.json")
    parser.add_argument(
        "--detail", help="path to write filter_detail.json (default: next to the other outputs)"
    )
    parser.add_argument("--top-n", type=int, default=DEFAULT_TOP_N)
    parser.add_argument("--dedup-threshold", type=float, default=DEFAULT_DEDUP_THRESHOLD)
    parser.add_argument(
        "--cluster-distance-threshold", type=float, default=DEFAULT_CLUSTER_DISTANCE_THRESHOLD
    )
    parser.add_argument("--consensus-min-count", type=int, default=DEFAULT_CONSENSUS_MIN_COUNT)
    parser.add_argument(
        "--cluster-mode", choices=["agglomerative", "hdbscan"], default="agglomerative"
    )
    parser.add_argument(
        "--hdbscan-min-cluster-size", type=int, default=DEFAULT_HDBSCAN_MIN_CLUSTER_SIZE
    )
    parser.add_argument("--min-tokens", type=int, default=DEFAULT_MIN_TOKENS)
    parser.add_argument("--oov-zipf-floor", type=float, default=DEFAULT_OOV_ZIPF_FLOOR)
    parser.add_argument("--max-oov-ratio", type=float, default=DEFAULT_MAX_OOV_RATIO)
    parser.add_argument("--surprisal-weight", type=float, default=DEFAULT_SURPRISAL_WEIGHT)
    parser.add_argument(
        "--fallback-embeddings",
        action="store_true",
        help="OFF by default. Swap in a local sentence-transformer (isolated, "
        "optional dep) as the paraphrase-aware escape hatch. Not on the hot path.",
    )
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)
    ideas_path, baseline_path, outliers_path, detail_path = _resolve_paths(args)

    ideas = load_ideas(ideas_path)
    result = filter_ideas(
        ideas,
        top_n=args.top_n,
        dedup_threshold=args.dedup_threshold,
        cluster_distance_threshold=args.cluster_distance_threshold,
        consensus_min_count=args.consensus_min_count,
        cluster_mode=args.cluster_mode,
        hdbscan_min_cluster_size=args.hdbscan_min_cluster_size,
        min_tokens=args.min_tokens,
        oov_zipf_floor=args.oov_zipf_floor,
        max_oov_ratio=args.max_oov_ratio,
        surprisal_weight=args.surprisal_weight,
        use_embeddings=args.fallback_embeddings,
    )
    _write_json(baseline_path, result.baseline)
    _write_json(outliers_path, result.outliers)
    _write_json(detail_path, {"rows": result.detail})

    print(
        f"filter.py: {result.baseline['cluster_count']} consensus cluster(s), "
        f"{result.outliers['count']} outlier(s) "
        f"(baseline={result.baseline['status']}, outliers={result.outliers['status']}); "
        f"wrote {baseline_path}, {outliers_path}, and {detail_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
