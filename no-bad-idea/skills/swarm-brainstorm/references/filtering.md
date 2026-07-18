# Stage 4: the outlier filter (embedding-free)

This is the method reference for `scripts/filter.py` and its primitives in
`scripts/stats.py`. It is written for a human reading the run directory who
wants to understand *why* a given idea landed in the baseline, in the outlier
set, or on the cutting-room floor — not as an API doc (the code and its
docstrings are the API).

Stage 4 is the gating component of the whole experiment. It defines both
sides of the final comparison: the **consensus baseline** (what the swarm
converged on — the conventional wisdom) and the **outliers** (the isolated,
well-formed one-offs that are the point of the exercise). A weak filter makes
the experiment's success metric unmeasurable, which is why this stage is built
and validated first, on synthetic fixtures, before any swarm exists.

## What it reads and writes

- **Reads** `ideas.json` — `{ideas: [{text, persona_id, constraint_id}],
  scheduled, returned}`. Provenance travels as ids, not echoed text.
- **Writes** `baseline.json` — the consensus clusters with their idea counts,
  or a `"no_consensus"` degenerate marker.
- **Writes** `outliers.json` — the top-N most-isolated well-formed ideas with
  provenance ids preserved unchanged, or a `"no_outliers"` blob sentinel (an
  empty list).

Both files are always written, even in degenerate cases. A sentinel is a valid
outcome expressed in valid JSON — it is never an error.

## Why embedding-free by default

The corpus is tiny (n ≈ 24–200) and each idea is one or two sentences. On text
that short and that few, character-n-gram TF-IDF is empirically competitive
with neural sentence embeddings, and it has three practical advantages here: it
is robust to typos and surface variation, it needs no model download or GPU,
and it runs instantly. Neural embeddings remain available behind
`--fallback-embeddings` as a paraphrase-aware escape hatch (see below), but they
are off by default and never touched on the hot path.

## The pipeline, step by step

1. **Vectorize (char-n-gram TF-IDF).** `TfidfVectorizer(analyzer="char_wb",
   ngram_range=(3,5))`. The clustering/similarity vocabulary is *pruned*
   (`min_df=2`) to drop hapax noise — but only once the corpus is large enough
   for that to leave distinctive fragments behind. On a small set, `min_df=2`
   keeps only common English fragments ("the", spaces) and makes every idea
   look spuriously similar, so below a corpus-size floor the vectorizer falls
   back to unpruned (`min_df=1`). Rarity/surprisal (step 5) is always computed
   on an *unpruned* tokenization, so a genuinely novel single word is not thrown
   away before it can be scored.

2. **Collapse near-duplicates.** Exact pairwise cosine similarity over the
   whole corpus; any pair at or above the dedup threshold (~0.75) folds into one
   representative. This is deliberately *exact* — at n ≤ 200 the n² comparisons
   are trivial, so MinHash/LSH would be scale-only over-engineering. Each
   representative carries a **weight** equal to how many raw ideas collapsed into
   it, so paraphrase spam cannot inflate the idea count and the consensus mass of
   a repeated idea is preserved.

3. **Cluster the survivors.** Agglomerative clustering on cosine distance, cut
   at a distance threshold (average linkage). HDBSCAN (`sklearn.cluster`, ≥1.3)
   is available as an alternate density mode via `--cluster-mode hdbscan`.
   DBSCAN is deliberately *not* offered: over sparse high-dimensional short-text
   vectors its single global `eps` collapses to all-noise or one-cluster.

4. **Extract the baseline.** A cluster whose **total weight** (summed duplicate
   counts of its members) reaches the consensus floor is a consensus cluster —
   it goes into `baseline.json` with its count. A high-weight dedup
   representative is itself consensus even if it is a lone point (a tight group
   of identical ideas is the densest possible consensus — that is exactly why
   dedup collapsed it), which matters especially in HDBSCAN mode where such a
   point is labelled "noise". If no cluster clears the floor, `baseline.json`
   carries the `"no_consensus"` degenerate marker.

5. **Gate, then rank the outliers.** Everything not in a consensus cluster is an
   isolated candidate. Before ranking, each candidate passes a lexical gate that
   suppresses typos, keyboard-mash, and word-salad — because **rarity is not
   novelty**, and raw isolation/rarity scoring floats gibberish to the top. The
   gate has two parts:
   - a **length floor** (a minimum number of real word tokens), and
   - an **OOV-ratio** check: the fraction of tokens unknown to `wordfreq`
     (below a zipf-frequency floor) must not exceed a maximum. Keyboard-mash and
     misspellings are out-of-vocabulary; a well-formed idea built from common
     words expressing an orthogonal concept is not, so it survives the gate and
     gets surfaced.

   Survivors of the gate are ranked by **isolation** in the similarity matrix
   (`1 − mean similarity to the rest of the corpus`) as the primary signal, with
   **lexical surprisal** (mean word-rarity over the unpruned tokenization) as a
   *secondary* feature only — a small weight, so isolation dominates the order.
   The top-N (default 30, configurable) are written to `outliers.json` in
   descending rank order.

## The four terminal conditions (and how to tell them apart)

These are distinct on purpose; downstream synthesis (U8) and blob-retry (U7)
branch on them:

| Condition | `baseline.json` | `outliers.json` | Meaning |
|---|---|---|---|
| Normal | `ok`, ≥1 cluster | `ok`, ≥1 outlier | The intended case. |
| **Blob** | `ok`, ≥1 cluster | `no_outliers`, `[]` | The swarm all converged; nothing isolated. Hand to blob-retry. |
| **Degenerate baseline** | `no_consensus`, `[]` | usually `ok` | Nothing converged into a consensus cluster (opposite of the blob). Report it, don't render a vacuous baseline. |
| Empty / trivial input | `no_consensus` | `no_outliers` | Nothing to filter; still valid JSON, no crash. |

Blob and degenerate-baseline are opposites and must never be conflated: a blob
is *too much* consensus (one giant cluster, no tails), a degenerate baseline is
*no* consensus at all.

## The `--fallback-embeddings` escape hatch

When lexical clustering degenerates on real data (surface-different paraphrases
that TF-IDF cannot see as the same idea), `--fallback-embeddings` swaps the
char-TF-IDF vectorizer for a local sentence-transformer. The rest of the
pipeline — exact similarity, dedup, clustering, gate, isolation ranking — is
unchanged and produces the same output schema. This path:

- is **off by default** and never exercised on the hot path;
- keeps `sentence-transformers` an **optional** dependency behind a lazy import
  (it is not in the default install; the code raises a clear message if the flag
  is used without it);
- exists because lexical methods catch *surface* novelty better than *semantic*
  novelty — that honest limitation is the reason the flag exists at all.

## Honest limitations

- The synthetic-fixture tests verify **algorithmic correctness only**. They
  assume the very baseline-vs-outlier separability the experiment is trying to
  establish. Whether this stack separates *real* swarm output is a separate,
  load-bearing checkpoint (U10) that tunes thresholds on one real run and judges
  pass/fail on a held-out run — it is not settled here.
- Every threshold in this doc (dedup ~0.75, the cluster distance cut, the
  consensus floor, the OOV/length gate cutoffs, the surprisal weight) is
  **config, not law**. Defaults are chosen to be correct on synthetic data;
  final tuning is deferred to the U10 real-data checkpoint.
- `stats.py` exposes *primitives only* (vectorize, pairwise similarity,
  isolation) and makes **no filtering decisions**. `filter.py` composes the
  decisions here; `calibrate.py` (U6) composes a diversity score on the same
  primitives. They share the notion of "similar" without sharing decision logic.
