import { useEffect, useState } from 'react';
import type { Decision, TickerState, MarketSnapshot } from '../lib/types';
import { getTicker, getTickerHistory } from '../lib/api';
import { ActionBadge, ScoreBar, SentimentBadge, fmtUSD, fmtPct, fmtAge, fmtTimestamp, ReasonTags } from './ui';
import { X, TrendingUp, TrendingDown, Activity } from 'lucide-react';
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
  BarChart, Bar, Cell,
} from 'recharts';

interface Props {
  ticker: string;
  decisions: Decision[];
  onClose: () => void;
}

export default function TickerDetail({ ticker, decisions, onClose }: Props) {
  const [state, setState] = useState<TickerState | null>(null);
  const [history, setHistory] = useState<MarketSnapshot[]>([]);

  useEffect(() => {
    getTicker(ticker).then(setState).catch(console.error);
    getTickerHistory(ticker, 200).then(setHistory).catch(console.error);
  }, [ticker]);

  // Component breakdown for bar chart
  const lastDecision = decisions[0];
  const components = lastDecision?.components
    ? [
        { name: 'Sentiment', value: lastDecision.components.sentiment_signal },
        { name: 'Velocity', value: lastDecision.components.velocity_signal },
        { name: 'Momentum', value: lastDecision.components.price_momentum_signal },
        { name: 'Confluence', value: lastDecision.components.confluence_bonus },
        { name: 'Manipulation', value: Math.abs(lastDecision.components.manipulation_penalty) * -1 },
      ]
    : null;

  const priceData = history
    .filter((h) => h.price_usd != null)
    .slice(-100)
    .map((h) => ({
      time: new Date(h.timestamp).toLocaleTimeString('en-US', { hour12: false }),
      price: h.price_usd,
    }));

  return (
    <div className="fixed inset-0 z-50 bg-black/70 flex items-start justify-center pt-10">
      <div className="bg-terminal-bg border border-terminal-border rounded-lg w-full max-w-4xl max-h-[90vh] overflow-auto shadow-2xl">
        {/* Header */}
        <div className="sticky top-0 bg-terminal-panel border-b border-terminal-border px-4 py-3 flex items-center justify-between z-10">
          <div className="flex items-center gap-3">
            <h2 className="text-lg font-bold font-mono text-terminal-accent">
              {ticker}
            </h2>
            {state?.name && (
              <span className="text-terminal-muted text-sm">{state.name}</span>
            )}
            {state?.last_decision && (
              <ActionBadge action={state.last_decision} />
            )}
          </div>
          <button onClick={onClose} className="text-terminal-muted hover:text-terminal-text">
            <X size={20} />
          </button>
        </div>

        <div className="p-4 grid grid-cols-1 lg:grid-cols-2 gap-4">
          {/* State summary */}
          <div className="space-y-3">
            <h3 className="text-sm font-semibold text-terminal-muted uppercase tracking-wide">
              Current State
            </h3>
            <div className="grid grid-cols-2 gap-2 text-xs font-mono">
              <div className="bg-terminal-panel p-2 rounded">
                <div className="text-terminal-muted">Score</div>
                <div className="flex items-center gap-2 mt-1">
                  <ScoreBar score={state?.composite_score ?? null} />
                  <span>{(state?.composite_score ?? 0).toFixed(4)}</span>
                </div>
              </div>
              <div className="bg-terminal-panel p-2 rounded">
                <div className="text-terminal-muted">Price</div>
                <div className="text-sm mt-1">{fmtUSD(state?.latest_price_usd)}</div>
              </div>
              <div className="bg-terminal-panel p-2 rounded">
                <div className="text-terminal-muted">Δ5m / Δ1h</div>
                <div className="mt-1">
                  <span className={(state?.price_change_5m ?? 0) >= 0 ? 'text-green-400' : 'text-red-400'}>
                    {fmtPct(state?.price_change_5m)}
                  </span>
                  {' / '}
                  <span className={(state?.price_change_1h ?? 0) >= 0 ? 'text-green-400' : 'text-red-400'}>
                    {fmtPct(state?.price_change_1h)}
                  </span>
                </div>
              </div>
              <div className="bg-terminal-panel p-2 rounded">
                <div className="text-terminal-muted">Liquidity</div>
                <div className="text-sm mt-1">{fmtUSD(state?.liquidity_usd)}</div>
              </div>
              <div className="bg-terminal-panel p-2 rounded">
                <div className="text-terminal-muted">Volume 24h</div>
                <div className="text-sm mt-1">{fmtUSD(state?.volume_24h)}</div>
              </div>
              <div className="bg-terminal-panel p-2 rounded">
                <div className="text-terminal-muted">Buy/Sell Ratio</div>
                <div className="text-sm mt-1">
                  {state?.buy_sell_ratio != null
                    ? state.buy_sell_ratio.toFixed(2)
                    : '—'}
                </div>
              </div>
              <div className="bg-terminal-panel p-2 rounded">
                <div className="text-terminal-muted">Mentions 15m</div>
                <div className="text-sm mt-1">{state?.mention_count_15m ?? '—'}</div>
              </div>
              <div className="bg-terminal-panel p-2 rounded">
                <div className="text-terminal-muted">Market Staleness</div>
                <div className="text-sm mt-1">{fmtAge(state?.market_updated_at)}</div>
              </div>
            </div>

            {/* Source breakdown */}
            {state?.source_breakdown_5m && (
              <div className="bg-terminal-panel p-2 rounded">
                <div className="text-xs text-terminal-muted mb-1">
                  Source Breakdown (5m)
                </div>
                <div className="flex gap-3 text-xs">
                  {Object.entries(state.source_breakdown_5m).map(([src, count]) => (
                    <span key={src} className="font-mono">
                      <span className="text-terminal-muted">{src}:</span>{' '}
                      {count}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Price chart */}
          <div>
            <h3 className="text-sm font-semibold text-terminal-muted uppercase tracking-wide mb-2">
              Price History
            </h3>
            {priceData.length > 1 ? (
              <ResponsiveContainer width="100%" height={200}>
                <LineChart data={priceData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#30363d" />
                  <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                  <YAxis
                    tick={{ fontSize: 10 }}
                    domain={['auto', 'auto']}
                    tickFormatter={(v) => `$${v}`}
                  />
                  <Tooltip
                    contentStyle={{
                      background: '#161b22',
                      border: '1px solid #30363d',
                      borderRadius: '4px',
                      fontSize: '12px',
                    }}
                    labelStyle={{ color: '#8b949e' }}
                  />
                  <Line
                    type="monotone"
                    dataKey="price"
                    stroke="#58a6ff"
                    dot={false}
                    strokeWidth={1.5}
                  />
                </LineChart>
              </ResponsiveContainer>
            ) : (
              <div className="text-terminal-muted text-xs text-center py-8">
                No price history available
              </div>
            )}

            {/* Component breakdown */}
            {components && (
              <div className="mt-4">
                <h3 className="text-sm font-semibold text-terminal-muted uppercase tracking-wide mb-2">
                  Component Breakdown
                </h3>
                <ResponsiveContainer width="100%" height={120}>
                  <BarChart data={components} layout="vertical">
                    <CartesianGrid strokeDasharray="3 3" stroke="#30363d" />
                    <XAxis type="number" domain={[-0.5, 0.5]} tick={{ fontSize: 10 }} />
                    <YAxis type="category" dataKey="name" tick={{ fontSize: 10 }} width={80} />
                    <Tooltip
                      contentStyle={{
                        background: '#161b22',
                        border: '1px solid #30363d',
                        borderRadius: '4px',
                        fontSize: '12px',
                      }}
                    />
                    <Bar dataKey="value" radius={[0, 2, 2, 0]}>
                      {components.map((entry, idx) => (
                        <Cell
                          key={idx}
                          fill={entry.value >= 0 ? '#00c853' : '#ff1744'}
                          fillOpacity={0.7}
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>
        </div>

        {/* Recent decisions */}
        <div className="border-t border-terminal-border px-4 py-3">
          <h3 className="text-sm font-semibold text-terminal-muted uppercase tracking-wide mb-2">
            Recent Decisions
          </h3>
          <div className="overflow-x-auto max-h-64 overflow-y-auto">
            <table className="w-full text-xs font-mono">
              <thead>
                <tr className="border-b border-terminal-border/50 text-terminal-muted">
                  <th className="text-left px-2 py-1">Time</th>
                  <th className="text-left px-2 py-1">Action</th>
                  <th className="text-right px-2 py-1">Score</th>
                  <th className="text-right px-2 py-1">Price</th>
                  <th className="text-right px-2 py-1">Δ5m</th>
                  <th className="text-left px-2 py-1">Reasons</th>
                </tr>
              </thead>
              <tbody>
                {decisions.map((d, i) => (
                  <tr
                    key={d.id || i}
                    className="border-b border-terminal-border/20 hover:bg-terminal-panel/30"
                  >
                    <td className="px-2 py-1 text-terminal-muted">
                      {fmtTimestamp(d.timestamp)}
                    </td>
                    <td className="px-2 py-1">
                      <ActionBadge action={d.action} />
                    </td>
                    <td className="px-2 py-1 text-right">
                      {d.composite_score.toFixed(4)}
                    </td>
                    <td className="px-2 py-1 text-right">
                      {fmtUSD(d.context.latest_price_usd)}
                    </td>
                    <td className="px-2 py-1 text-right">
                      {fmtPct(d.context.price_change_5m)}
                    </td>
                    <td className="px-2 py-1">
                      <ReasonTags reasons={d.reasons} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
