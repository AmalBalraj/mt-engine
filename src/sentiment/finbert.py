"""Tier 2 sentiment — FinBERT (ProsusAI/finbert).

A BERT model fine-tuned on financial text. Slower than VADER (~50ms/post on
CPU) but much better at "JUP is mooning" vs "JUP is overbought". Loaded once
at engine startup; CPU inference is fine (no GPU required).

`transformers` + `torch` are imported lazily inside the loader so that unit
tests (which mock the model) and the rest of the engine don't pay the import
cost — and so the package set stays optional for environments that only run
the VADER tier.

FinBERT outputs three class probabilities (positive / negative / neutral). We
collapse them to the engine's [-1, 1] convention:

    sentiment  = positive_prob - negative_prob
    confidence = max(positive_prob, negative_prob, neutral_prob)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger("sentiment.finbert")

MODEL_NAME = "finbert"
HF_MODEL_ID = "ProsusAI/finbert"

# Cap so a pathological mega-post can't blow up tokenisation time/memory.
MAX_TOKENS = 512


@dataclass
class FinBertResult:
    """FinBERT's verdict for one piece of text (no post metadata attached)."""

    sentiment: float       # positive_prob - negative_prob, in [-1, 1]
    confidence: float      # max class probability, in [0, 1]
    probabilities: dict[str, float]  # {"positive","negative","neutral"} for debugging


class FinBertScorer:
    """
    Wraps the HuggingFace FinBERT model. `score_batch` runs the transformer on
    a list of texts in one forward pass (used by the batcher); `score` is the
    single-text convenience wrapper.

    Inference is synchronous/CPU-bound — callers running inside the event loop
    should dispatch `score_batch` via `asyncio.to_thread` (the batcher does).
    """

    def __init__(self, model_id: str = HF_MODEL_ID):
        # Lazy, local imports: heavy and optional.
        import torch
        from transformers import (
            AutoModelForSequenceClassification,
            AutoTokenizer,
        )

        self._torch = torch
        logger.info(f"Loading FinBERT model {model_id} (first run downloads ~400MB)")
        self._tokenizer = AutoTokenizer.from_pretrained(model_id)
        self._model = AutoModelForSequenceClassification.from_pretrained(model_id)
        self._model.eval()
        # Map the model's own label order to our names rather than assuming a
        # fixed index — ProsusAI/finbert is {0:positive, 1:negative, 2:neutral}
        # but reading id2label keeps us correct if that ever changes.
        self._labels = {
            idx: str(label).lower()
            for idx, label in self._model.config.id2label.items()
        }
        logger.info(f"FinBERT loaded; labels={self._labels}")

    def score_batch(self, texts: list[str]) -> list[FinBertResult]:
        if not texts:
            return []
        torch = self._torch
        inputs = self._tokenizer(
            [t or "" for t in texts],
            return_tensors="pt",
            padding=True,
            truncation=True,
            max_length=MAX_TOKENS,
        )
        with torch.no_grad():
            logits = self._model(**inputs).logits
        probs = torch.softmax(logits, dim=-1)
        results: list[FinBertResult] = []
        for row in probs:
            by_label = {
                self._labels[i]: float(row[i].item()) for i in range(row.shape[0])
            }
            pos = by_label.get("positive", 0.0)
            neg = by_label.get("negative", 0.0)
            neu = by_label.get("neutral", 0.0)
            results.append(
                FinBertResult(
                    sentiment=pos - neg,
                    confidence=max(pos, neg, neu),
                    probabilities=by_label,
                )
            )
        return results

    def score(self, text: str) -> FinBertResult:
        return self.score_batch([text])[0]


__all__ = ["FinBertScorer", "FinBertResult", "MODEL_NAME", "HF_MODEL_ID"]
