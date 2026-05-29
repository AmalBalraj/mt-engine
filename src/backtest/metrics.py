from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict

from src.backtest.outcomes import DecisionOutcome
from src.models.decision import Action, Decision


ACTIONS = [a.value for a in Action]


def compute_metrics(
    decisions: list[Decision],
    outcomes: list[DecisionOutcome],
    blocked_reasons: Counter[str] | None = None,
) -> dict:
    blocked_reasons = blocked_reasons or Counter()
    outcome_by_id = {o.decision_id: o for o in outcomes}
    totals = Counter(d.action.value for d in decisions)
    per_ticker: dict[str, dict] = defaultdict(_blank_metrics)

    good = bad = 0
    cumulative_return = 0.0
    for decision in decisions:
        ticker_metrics = per_ticker[decision.ticker]
        ticker_metrics["decisions_by_action"][decision.action.value] += 1
        outcome = outcome_by_id.get(decision.id)
        if outcome is None:
            continue
        if outcome.classification == "good":
            good += 1
            ticker_metrics["good"] += 1
        elif outcome.classification == "bad":
            bad += 1
            ticker_metrics["bad"] += 1
        if decision.action != Action.HOLD:
            ret = outcome.returns.get("1h")
            if ret is not None:
                signed = -ret if decision.action in (Action.SELL, Action.STRONG_SELL) else ret
                sized = 0.01 * signed
                cumulative_return += sized
                ticker_metrics["hypothetical_cumulative_return"] += sized

    for data in per_ticker.values():
        data["decisions_by_action"] = _action_counts(data["decisions_by_action"])
        data["hit_rate"] = _hit_rate(data["good"], data["bad"])

    return {
        "decisions_by_action": _action_counts(totals),
        "hit_rate": _hit_rate(good, bad),
        "good": good,
        "bad": bad,
        "hypothetical_cumulative_return": cumulative_return,
        "per_ticker": dict(sorted(per_ticker.items())),
        "risk_gate_blocked": dict(sorted(blocked_reasons.items())),
        "outcomes": [asdict(o) for o in outcomes],
    }


def summarize_metrics(metrics: dict, run_id: str) -> str:
    counts = metrics["decisions_by_action"]
    return "\n".join(
        [
            f"Backtest run {run_id}",
            f"Decisions: " + ", ".join(f"{a}={counts.get(a, 0)}" for a in ACTIONS),
            f"Hit rate: {_pct(metrics['hit_rate'])}",
            f"Hypothetical cumulative return: {metrics['hypothetical_cumulative_return']:.4%}",
            f"Risk blocks: {metrics['risk_gate_blocked'] or {}}",
        ]
    )


def _blank_metrics() -> dict:
    return {
        "decisions_by_action": Counter(),
        "good": 0,
        "bad": 0,
        "hit_rate": None,
        "hypothetical_cumulative_return": 0.0,
    }


def _action_counts(counter: Counter) -> dict[str, int]:
    return {action: int(counter.get(action, 0)) for action in ACTIONS}


def _hit_rate(good: int, bad: int) -> float | None:
    denom = good + bad
    return None if denom == 0 else good / denom


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


__all__ = ["compute_metrics", "summarize_metrics"]
