import { useState, useMemo } from 'react';
import type { TickerState } from '../lib/types';
import { ActionBadge, ScoreBar, SentimentBadge, fmtUSD, fmtPct, fmtAge } from './ui';
import { ArrowUpDown, Search } from 'lucide-react';

interface Props {
  tickers: TickerState[];
  onTickerClick: (ticker: string) => void;
}

type SortKey = keyof TickerState | '';
type SortDir = 'asc' | 'desc';

export default function TickerGrid({ tickers, onTickerClick }: Props) {
  const [search, setSearch] = useState('');
  const [sortKey, setSortKey] = useState<SortKey>('last_decision_at');
  const [sortDir, setSortDir] = useState<SortDir>('desc');
  const [actionFilter, setActionFilter] = useState<string>('');

  const filtered = useMemo(() => {
    let result = [...tickers];

    if (search) {
      const q = search.toLowerCase();
      result = result.filter(
        (t) =>
          t.ticker.toLowerCase().includes(q) ||
          (t.name && t.name.toLowerCase().includes(q))
      );
    }

    if (actionFilter) {
      result = result.filter((t) => t.last_decision === actionFilter);
    }

    if (sortKey) {
      result.sort((a, b) => {
        const av = a[sortKey];
        const bv = b[sortKey];
        if (av == null && bv == null) return 0;
        if (av == null) return 1;
        if (bv == null) return -1;
        if (av < bv) return sortDir === 'asc' ? -1 : 1;
        if (av > bv) return sortDir === 'asc' ? 1 : -1;
        return 0;
      });
    }

    return result;
  }, [tickers, search, sortKey, sortDir, actionFilter]);

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortKey(key);
      setSortDir('desc');
    }
  };

  const actions = ['STRONG_BUY', 'BUY', 'HOLD', 'SELL', 'STRONG_SELL'];

  if (!tickers || tickers.length === 0) {
    return (
      <div className="p-8 text-center text-terminal-muted">
        No ticker data yet. Waiting for engine state...
      </div>
    );
  }

  return (
    <div className="overflow-x-auto">
      {/* Search and filters */}
      <div className="sticky top-0 bg-terminal-bg border-b border-terminal-border px-3 py-2 flex items-center gap-3 z-10">
        <div className="relative">
          <Search size={14} className="absolute left-2 top-1/2 -translate-y-1/2 text-terminal-muted" />
          <input
            type="text"
            placeholder="Filter tickers..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-7 pr-3 py-1 text-xs bg-terminal-panel border border-terminal-border rounded text-terminal-text placeholder-terminal-muted focus:outline-none focus:border-terminal-accent w-40"
          />
        </div>
        <div className="flex gap-1">
          {['', ...actions].map((a) => (
            <button
              key={a || 'all'}
              onClick={() => setActionFilter(a)}
              className={`px-2 py-0.5 text-[11px] rounded font-mono transition-colors ${
                actionFilter === a
                  ? 'bg-terminal-accent text-white'
                  : 'bg-terminal-panel text-terminal-muted hover:text-terminal-text'
              }`}
            >
              {a || 'All'}
            </button>
          ))}
        </div>
        <span className="text-xs text-terminal-muted ml-auto">
          {filtered.length} of {tickers.length}
        </span>
      </div>

      <table className="w-full text-xs font-mono">
        <thead>
          <tr className="border-b border-terminal-border text-terminal-muted">
            <th className="text-left px-3 py-2 w-16">Ticker</th>
            <th className="text-left px-3 py-2 w-24">Action</th>
            <th
              className="text-right px-3 py-2 w-16 cursor-pointer hover:text-terminal-text"
              onClick={() => handleSort('composite_score')}
            >
              Score
            </th>
            <th
              className="text-right px-3 py-2 w-20 cursor-pointer hover:text-terminal-text"
              onClick={() => handleSort('latest_price_usd')}
            >
              Price
            </th>
            <th
              className="text-right px-3 py-2 w-16 cursor-pointer hover:text-terminal-text"
              onClick={() => handleSort('price_change_5m')}
            >
              Δ5m
            </th>
            <th className="text-right px-3 py-2 w-16">
              Senti
            </th>
            <th
              className="text-right px-3 py-2 w-16 cursor-pointer hover:text-terminal-text"
              onClick={() => handleSort('velocity_zscore')}
            >
              Vel Z
            </th>
            <th className="text-right px-3 py-2 w-20">Liq</th>
            <th className="text-right px-3 py-2 w-12">Age</th>
          </tr>
        </thead>
        <tbody>
          {filtered.map((t) => (
            <tr
              key={t.ticker}
              className="border-b border-terminal-border/30 hover:bg-terminal-panel/50 transition-colors cursor-pointer"
              onClick={() => onTickerClick(t.ticker)}
            >
              <td className="px-3 py-1.5">
                <span className="text-terminal-accent font-bold hover:underline">
                  {t.ticker}
                </span>
                {t.name && (
                  <span className="text-terminal-muted ml-1 text-[10px]">
                    {t.name}
                  </span>
                )}
              </td>
              <td className="px-3 py-1.5">
                <ActionBadge action={t.last_decision || 'HOLD'} />
              </td>
              <td className="px-3 py-1.5 text-right">
                <div className="flex items-center justify-end gap-1.5">
                  <ScoreBar score={t.composite_score} />
                  <span
                    className={
                      (t.composite_score ?? 0) >= 0
                        ? 'text-green-400'
                        : 'text-red-400'
                    }
                  >
                    {t.composite_score?.toFixed(3) ?? '—'}
                  </span>
                </div>
              </td>
              <td className="px-3 py-1.5 text-right">
                {fmtUSD(t.latest_price_usd)}
              </td>
              <td className="px-3 py-1.5 text-right">
                <span
                  className={
                    (t.price_change_5m ?? 0) >= 0
                      ? 'text-green-400'
                      : 'text-red-400'
                  }
                >
                  {fmtPct(t.price_change_5m)}
                </span>
              </td>
              <td className="px-3 py-1.5 text-right">
                <SentimentBadge value={t.sentiment_avg_15m} />
              </td>
              <td className="px-3 py-1.5 text-right">
                {t.velocity_zscore != null ? (
                  <span
                    className={
                      t.velocity_zscore > 2.0
                        ? 'text-yellow-400 font-bold'
                        : 'text-terminal-muted'
                    }
                  >
                    {t.velocity_zscore.toFixed(1)}
                    {t.velocity_zscore > 2.0 ? ' ⚡' : ''}
                  </span>
                ) : (
                  <span className="text-terminal-muted">—</span>
                )}
              </td>
              <td className="px-3 py-1.5 text-right text-terminal-muted">
                {fmtUSD(t.liquidity_usd)}
              </td>
              <td className="px-3 py-1.5 text-right text-terminal-muted">
                {fmtAge(t.market_updated_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
