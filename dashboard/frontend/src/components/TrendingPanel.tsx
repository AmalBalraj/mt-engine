import { useEffect, useState } from 'react';
import type { TrendingTicker } from '../lib/types';
import { getTrending } from '../lib/api';
import { Zap, TrendingUp } from 'lucide-react';

interface Props {
  onTickerClick: (ticker: string) => void;
}

export default function TrendingPanel({ onTickerClick }: Props) {
  const [trending, setTrending] = useState<TrendingTicker[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getTrending(0, 30)
      .then(setTrending)
      .catch(console.error)
      .finally(() => setLoading(false));

    const interval = setInterval(() => {
      getTrending(0, 30).then(setTrending).catch(() => {});
    }, 15000);
    return () => clearInterval(interval);
  }, []);

  if (loading) {
    return (
      <div className="p-8 text-center text-terminal-muted">
        Loading trending data...
      </div>
    );
  }

  if (!trending || trending.length === 0) {
    return (
      <div className="p-8 text-center text-terminal-muted">
        No velocity data yet. Waiting for scraper...
      </div>
    );
  }

  return (
    <div className="p-2">
      <div className="mb-3 px-2 flex items-center gap-2">
        <Zap size={16} className="text-yellow-400" />
        <span className="text-sm font-semibold text-terminal-text">
          Trending — Velocity Spikes
        </span>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-xs font-mono">
          <thead>
            <tr className="border-b border-terminal-border text-terminal-muted">
              <th className="text-left px-3 py-2">Ticker</th>
              <th className="text-right px-3 py-2">Z-Score</th>
              <th className="text-right px-3 py-2">Mentions</th>
              <th className="text-right px-3 py-2">Per Min</th>
              <th className="text-right px-3 py-2">5m</th>
              <th className="text-right px-3 py-2">15m</th>
              <th className="text-right px-3 py-2">1h</th>
              <th className="text-left px-3 py-2">Sources</th>
            </tr>
          </thead>
          <tbody>
            {trending.map((t) => (
              <tr
                key={t.ticker}
                className="border-b border-terminal-border/30 hover:bg-terminal-panel/50 transition-colors cursor-pointer"
                onClick={() => onTickerClick(t.ticker)}
              >
                <td className="px-3 py-1.5">
                  <span className="text-terminal-accent font-bold hover:underline">
                    {t.ticker}
                  </span>
                </td>
                <td className="px-3 py-1.5 text-right">
                  <span
                    className={
                      t.zscore > 2.0
                        ? 'text-yellow-400 font-bold'
                        : t.zscore > 1.0
                        ? 'text-green-400'
                        : 'text-terminal-muted'
                    }
                  >
                    {t.zscore.toFixed(2)}
                    {t.zscore > 2.0 ? ' ⚡' : ''}
                  </span>
                </td>
                <td className="px-3 py-1.5 text-right text-terminal-muted">
                  {t.mention_count}
                </td>
                <td className="px-3 py-1.5 text-right text-terminal-muted">
                  {t.mentions_per_minute.toFixed(1)}
                </td>
                <td className="px-3 py-1.5 text-right text-terminal-muted">
                  {t.window_counts['5m'] ?? '—'}
                </td>
                <td className="px-3 py-1.5 text-right text-terminal-muted">
                  {t.window_counts['15m'] ?? '—'}
                </td>
                <td className="px-3 py-1.5 text-right text-terminal-muted">
                  {t.window_counts['1h'] ?? '—'}
                </td>
                <td className="px-3 py-1.5">
                  <div className="flex gap-2 text-[10px] text-terminal-muted">
                    {Object.entries(t.sources).map(([src, count]) => (
                      <span key={src}>
                        {src}:{Number(count)}
                      </span>
                    ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
