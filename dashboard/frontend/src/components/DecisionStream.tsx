import type { Decision } from '../lib/types';
import { ActionBadge, ScoreBar, fmtUSD, fmtPct, fmtTimestamp, ReasonTags } from './ui';

interface Props {
  decisions: Decision[];
  onTickerClick: (ticker: string) => void;
}

export default function DecisionStream({ decisions, onTickerClick }: Props) {
  if (!decisions || decisions.length === 0) {
    return (
      <div className="p-8 text-center text-terminal-muted">
        No decisions yet. Waiting for engine data...
      </div>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs font-mono">
        <thead>
          <tr className="border-b border-terminal-border text-terminal-muted sticky top-0 bg-terminal-bg">
            <th className="text-left px-3 py-2 w-16">Time</th>
            <th className="text-left px-3 py-2 w-16">Ticker</th>
            <th className="text-left px-3 py-2 w-24">Action</th>
            <th className="text-right px-3 py-2 w-20">Score</th>
            <th className="text-right px-3 py-2 w-20">Price</th>
            <th className="text-right px-3 py-2 w-20">Δ5m</th>
            <th className="text-left px-3 py-2 w-40">Signals</th>
            <th className="text-left px-3 py-2">Reasons</th>
          </tr>
        </thead>
        <tbody>
          {decisions.map((d, i) => (
            <tr
              key={d.id || i}
              className="border-b border-terminal-border/30 hover:bg-terminal-panel/50 transition-colors"
            >
              <td className="px-3 py-1.5 text-terminal-muted whitespace-nowrap">
                {fmtTimestamp(d.timestamp)}
              </td>
              <td className="px-3 py-1.5">
                <button
                  className="text-terminal-accent hover:underline font-bold"
                  onClick={() => onTickerClick(d.ticker)}
                >
                  {d.ticker}
                </button>
              </td>
              <td className="px-3 py-1.5">
                <ActionBadge action={d.action} />
              </td>
              <td className="px-3 py-1.5 text-right">
                <div className="flex items-center justify-end gap-2">
                  <ScoreBar score={d.composite_score} />
                  <span
                    className={
                      d.composite_score >= 0 ? 'text-green-400' : 'text-red-400'
                    }
                  >
                    {d.composite_score.toFixed(4)}
                  </span>
                </div>
              </td>
              <td className="px-3 py-1.5 text-right">
                {fmtUSD(d.context.latest_price_usd)}
              </td>
              <td className="px-3 py-1.5 text-right">
                <span
                  className={
                    (d.context.price_change_5m ?? 0) >= 0
                      ? 'text-green-400'
                      : 'text-red-400'
                  }
                >
                  {fmtPct(d.context.price_change_5m)}
                </span>
              </td>
              <td className="px-3 py-1.5">
                <div className="flex gap-2 text-[10px]">
                  <span title="Sentiment signal">
                    S:{d.components.sentiment_signal.toFixed(2)}
                  </span>
                  <span title="Velocity signal">
                    V:{d.components.velocity_signal.toFixed(2)}
                  </span>
                  <span title="Price momentum signal">
                    M:{d.components.price_momentum_signal.toFixed(2)}
                  </span>
                  <span title="Confluence bonus">
                    C:{d.components.confluence_bonus.toFixed(2)}
                  </span>
                  <span title="Manipulation penalty">
                    N:{d.components.manipulation_penalty.toFixed(2)}
                  </span>
                </div>
              </td>
              <td className="px-3 py-1.5">
                <ReasonTags reasons={d.reasons} />
                {d.risk_gate.checks_failed.length > 0 && (
                  <span className="ml-1 text-[10px] text-red-400">
                    ⚠ {d.risk_gate.checks_failed.join(', ')}
                  </span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
