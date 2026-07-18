"""Shared similarity primitives for the swarm-brainstorm Stage 4 filter.

Per KTD5 this module exposes *primitives only* — vectorization, an exact
pairwise-similarity matrix, and isolation scoring. It makes **no filtering
decisions** of its own. `filter.py` composes cluster assignments + isolation
ranks on these primitives; `calibrate.py` (U6) composes a scalar diversity
score on the same primitives. Keeping the decision logic out of here is what
lets the two stages share a consistent notion of "similar" without coupling
their logic (the inappropriate-intimacy trap KTD5 warns about).

Design choices (KTD3):
- Default representation is character-n-gram TF-IDF
  (`analyzer="char_wb", ngram_range=(3,5), min_df=2`), robust to typos and
  surface variation and empirically competitive with neural embeddings on very
  short text.
- Similarity is exact cosine over the whole (tiny, n<=~200) corpus. No
  MinHash/LSH — at n<=200 the n^2 comparisons run instantly, so approximate
  neighbour search would be over-engineering.
"""

from __future__ import annotations

from typing import Sequence

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


DEFAULT_NGRAM_RANGE = (3, 5)
DEFAULT_MIN_DF = 2


def char_tfidf(
    texts: Sequence[str],
    *,
    ngram_range: tuple[int, int] = DEFAULT_NGRAM_RANGE,
    min_df: int = DEFAULT_MIN_DF,
):
    """Vectorize ``texts`` as character-n-gram TF-IDF.

    Returns ``(matrix, vectorizer)`` where ``matrix`` is a sparse
    ``(n_texts, n_features)`` TF-IDF matrix.

    Raises ``ValueError`` (from scikit-learn) when the vocabulary prunes to
    empty — e.g. a corpus too small for ``min_df`` to keep any term. Callers
    that must survive tiny corpora should catch that and retry with
    ``min_df=1``; this primitive does not make that decision for them.
    """
    vectorizer = TfidfVectorizer(
        analyzer="char_wb",
        ngram_range=ngram_range,
        min_df=min_df,
    )
    matrix = vectorizer.fit_transform(texts)
    return matrix, vectorizer


def pairwise_similarity(matrix) -> np.ndarray:
    """Exact pairwise cosine similarity matrix for ``matrix``.

    Works on either a sparse TF-IDF matrix or a dense embedding array (so the
    ``--fallback-embeddings`` path can reuse it unchanged). The result is a
    dense ``(n, n)`` float array with values clipped to ``[0, 1]`` (cosine of
    non-negative TF-IDF vectors is already non-negative; the clip only guards
    against tiny floating-point excursions and negative embedding cosines).
    """
    sim = cosine_similarity(matrix)
    np.clip(sim, 0.0, 1.0, out=sim)
    np.fill_diagonal(sim, 1.0)
    return sim


def isolation_scores(similarity: np.ndarray) -> np.ndarray:
    """Isolation of each point: ``1 - mean similarity to all other points``.

    Higher means more isolated (less similar to the rest of the corpus). This
    is a pure geometric primitive — it does not know or care what counts as an
    "outlier"; that threshold/ranking decision belongs to the caller.

    A lone point (n == 1) has no neighbours and is treated as maximally
    isolated (score 1.0). An empty input yields an empty array.
    """
    similarity = np.asarray(similarity, dtype=float)
    n = similarity.shape[0]
    if n == 0:
        return np.zeros(0, dtype=float)
    if n == 1:
        return np.ones(1, dtype=float)

    off_diagonal = similarity.copy()
    np.fill_diagonal(off_diagonal, 0.0)
    mean_similarity = off_diagonal.sum(axis=1) / (n - 1)
    return 1.0 - mean_similarity
