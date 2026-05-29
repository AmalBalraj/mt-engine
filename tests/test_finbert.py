"""FinBERT Tier 2 tests.

Unit tests mock the transformer (real `torch` math, fake model weights) so
the probability → sentiment/confidence conversion is exercised without the
~400MB model download. One heavy integration test loads the real model and is
skipped when MT_ENGINE_SKIP_HEAVY=1 (the default CI path).
"""

import os

import pytest

from src.sentiment.finbert import FinBertScorer


def _fake_scorer(logits_rows):
    """Build a FinBertScorer wired to a fake model returning fixed logits."""
    import torch

    class _Out:
        def __init__(self, logits):
            self.logits = logits

    class _Model:
        def __init__(self, logits):
            self._logits = logits

        def __call__(self, **_kwargs):
            return _Out(self._logits)

    scorer = object.__new__(FinBertScorer)
    scorer._torch = torch
    scorer._labels = {0: "positive", 1: "negative", 2: "neutral"}
    scorer._tokenizer = lambda texts, **kw: {"input_ids": torch.zeros(len(texts), 1)}
    scorer._model = _Model(torch.tensor(logits_rows))
    return scorer


def test_finbert_positive_dominant():
    scorer = _fake_scorer([[3.0, 0.0, 0.0]])  # positive >> negative/neutral
    [res] = scorer.score_batch(["JUP is breaking out, huge volume"])
    assert res.sentiment > 0.5          # pos - neg is large and positive
    assert 0.0 <= res.confidence <= 1.0
    assert res.confidence == max(res.probabilities.values())
    assert res.probabilities["positive"] > res.probabilities["negative"]


def test_finbert_negative_dominant():
    scorer = _fake_scorer([[0.0, 3.0, 0.0]])  # negative dominant
    [res] = scorer.score_batch(["JUP is crashing, rug pull"])
    assert res.sentiment < -0.5


def test_finbert_neutral_dominant():
    scorer = _fake_scorer([[0.0, 0.0, 3.0]])  # neutral dominant
    [res] = scorer.score_batch(["JUP token exists"])
    assert abs(res.sentiment) < 0.2     # pos ≈ neg → near zero
    assert res.confidence == pytest.approx(res.probabilities["neutral"])


def test_finbert_batch_preserves_order():
    scorer = _fake_scorer([[3.0, 0.0, 0.0], [0.0, 3.0, 0.0]])
    results = scorer.score_batch(["bullish", "bearish"])
    assert len(results) == 2
    assert results[0].sentiment > 0
    assert results[1].sentiment < 0


def test_finbert_empty_batch():
    scorer = _fake_scorer([[0.0, 0.0, 0.0]])
    assert scorer.score_batch([]) == []


@pytest.mark.skipif(
    os.environ.get("MT_ENGINE_SKIP_HEAVY") == "1",
    reason="heavy: loads the real FinBERT model (~400MB)",
)
def test_finbert_real_model_heavy():
    """Integration: load ProsusAI/finbert and score three hand-picked lines."""
    scorer = FinBertScorer()
    bullish, bearish, neutral = scorer.score_batch(
        [
            "Profits surged and the company beat every earnings estimate.",
            "The firm collapsed into bankruptcy after massive losses.",
            "The company released its quarterly report on Tuesday.",
        ]
    )
    assert bullish.sentiment > 0.2
    assert bearish.sentiment < -0.2
    assert abs(neutral.sentiment) < bullish.sentiment
    for r in (bullish, bearish, neutral):
        assert 0.0 <= r.confidence <= 1.0
