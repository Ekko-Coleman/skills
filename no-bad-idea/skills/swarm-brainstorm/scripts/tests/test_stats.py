"""Tests for the stats.py similarity primitives (KTD5: primitives, no decisions)."""

import numpy as np
import pytest

import stats


def test_char_tfidf_shape_and_type():
    texts = [
        "solar powered water pump",
        "solar powered water filter",
        "cardboard rocket to mars",
        "cardboard rocket to the moon",
    ]
    matrix, vectorizer = stats.char_tfidf(texts, min_df=2)
    assert matrix.shape[0] == 4
    assert matrix.shape[1] == len(vectorizer.get_feature_names_out())
    assert matrix.shape[1] > 0


def test_char_tfidf_empty_vocab_raises_for_caller_to_handle():
    # A single doc with min_df=2 prunes every term -> empty vocabulary.
    # The primitive raises; filter.py is responsible for the min_df=1 fallback.
    with pytest.raises(ValueError):
        stats.char_tfidf(["a lonely single idea"], min_df=2)


def test_pairwise_similarity_is_symmetric_unit_diagonal_and_bounded():
    texts = [
        "reduce food waste with community fridges",
        "community fridges reduce food waste",
        "launch a satellite made of ice",
    ]
    matrix, _ = stats.char_tfidf(texts, min_df=1)
    sim = stats.pairwise_similarity(matrix)
    assert sim.shape == (3, 3)
    assert np.allclose(np.diag(sim), 1.0)
    assert np.allclose(sim, sim.T)
    assert sim.min() >= 0.0 and sim.max() <= 1.0
    # The two paraphrases are more similar to each other than to the outlier.
    assert sim[0, 1] > sim[0, 2]


def test_isolation_scores_rank_isolated_point_highest():
    # Three near-identical + one very different.
    texts = [
        "solar powered water pump for villages",
        "solar powered water pump for towns",
        "solar powered water pump for farms",
        "a philosophy of time expressed through jazz",
    ]
    matrix, _ = stats.char_tfidf(texts, min_df=1)
    sim = stats.pairwise_similarity(matrix)
    isolation = stats.isolation_scores(sim)
    assert isolation.shape == (4,)
    # The odd one out is the most isolated.
    assert int(np.argmax(isolation)) == 3


def test_isolation_scores_edge_sizes():
    assert stats.isolation_scores(np.zeros((0, 0))).shape == (0,)
    assert np.allclose(stats.isolation_scores(np.ones((1, 1))), [1.0])


def test_isolation_scores_identical_corpus_is_minimally_isolated():
    # All-identical -> similarity all 1 -> isolation all 0.
    sim = np.ones((4, 4))
    isolation = stats.isolation_scores(sim)
    assert np.allclose(isolation, 0.0)
