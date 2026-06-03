import { useEffect, useState } from 'react';
import type { Decision } from '../lib/types';
import { getBlockedDecisions } from '../lib/api';
import { ActionBadge, fmtScore, fmtUSD, fmtPct, fmtTimestamp } from './ui';
import { ShieldAlert, ShieldX } from 'lucide-react';

interface Props {
  onTickerClick: (ticker: string) => void;
}

export default function BlockedDecisions({ onTickerClick }: Props) {
  const [blocked, setBlocked] = useState<Decision[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getBlockedDecisions(50)
      .then(setBlocked)
      .catch(console.error)
      .finally(() => setLoading(false));
    // Refresh every 30s
    const interval = setInterval(() => {
      getBlockedDecisions(50).then(setBlocked).catch(() => {});
    }, 30000);
    return () => clearInterval(interval);
  }, []);

  if (loading) {
    return (
      <div className="p-8 text-center text-terminal-muted">
        Loading blocked decisions...
      </div>
    );
  }

  if (!blocked || blocked.length === 0) {
    return (
      <div className="p-8 text-center text-terminal-muted">
        <ShieldAlert size={24} className="mx-auto mb-2 text-green-500" />
        No blocked decisions. All risk gates passing.
      </div>
    );
  }

  return (
    <div className="overflow-x-auto p-2">
      <div className="mb-3 px-2 flex items-center gap-2">
        <ShieldX size={16} className="text-yellow-500" />
        <span className="text-sm font-semibold text-terminal-text">
          {blocked.length} decisions with risk gate failures
        </span>
      </div>
      <table className="w-full text-xs font-mono">
        <thead>
          <tr className="border-b border-terminal-border text-terminal-muted">
            <th className="text-left px-3 py-2 w-16">Time</th>
            <th className="text-left px-3 py-2 w-16">Ticker</th>
            <th className="text-left px-3 py-2 w-24">Action</th>
            <th className="text-right px-3 py-2 w-16">Score</th>
            <th className="text-right px-3 py-2 w-20">Price</th>
            <th className="text-right px-3 py-2 w-16">Δ5m</th>
            <th className="text-left px-3 py-2">Failed Checks</th>
          </tr>
        </thead>
        <tbody>
          {blocked.map((d, i) => (
            <tr
              key={d.id || i}
              className="border-b border-terminal-border/30 hover:bg-terminal-panel/50 transition-colors bg-red-900/10"
            >
              <td className="px-3 py-1.5 text-terminal-muted">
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
                {fmtScore(d.composite_score)}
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
                <div className="flex flex-wrap gap-1">
                  {d.risk_gate.checks_failed.map((check) => (
                    <span
                      key={check}
                      className="px-1.5 py-0.5 rounded text-[10px] bg-red-900/50 text-red-300 border border-red-800"
                      title={check}
                    >
                      {check.replace(/_/g, ' ')}
                    </span>
                  ))}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
