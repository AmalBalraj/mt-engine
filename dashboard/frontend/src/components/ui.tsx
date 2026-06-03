import type { Decision } from '../lib/types';

// ── Formatting helpers ────────────────────────────────────────────────

export function fmtScore(s: number | null | undefined): string {
  if (s == null) return '—';
  return s.toFixed(4);
}

export function fmtPct(v: number | null | undefined): string {
  if (v == null) return '—';
  const pct = v * 100;
  const sign = pct >= 0 ? '+' : '';
  return `${sign}${pct.toFixed(2)}%`;
}

export function fmtUSD(v: number | null | undefined): string {
  if (v == null) return '—';
  if (v >= 1_000_000) return `$${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1_000) return `$${(v / 1_000).toFixed(1)}K`;
  if (v >= 1) return `$${v.toFixed(2)}`;
  if (v >= 0.01) return `$${v.toFixed(4)}`;
  if (v >= 0.001) return `$${v.toFixed(5)}`;
  if (v >= 0.00001) return `$${v.toFixed(7)}`;
  return `$${v.toFixed(8)}`;
}

export function fmtTimestamp(ts: string | null | undefined): string {
  if (!ts) return '—';
  try {
    const d = new Date(ts);
    return d.toLocaleTimeString('en-US', { hour12: false });
  } catch {
    return ts.slice(11, 19) || ts;
  }
}

export function fmtAge(ts: string | null | undefined): string {
  if (!ts) return '—';
  try {
    const age = (Date.now() - new Date(ts).getTime()) / 1000;
    if (age < 60) return `${Math.round(age)}s`;
    if (age < 3600) return `${Math.round(age / 60)}m`;
    return `${Math.round(age / 3600)}h`;
  } catch {
    return '—';
  }
}

// ── Action badge ──────────────────────────────────────────────────────

const actionClasses: Record<string, string> = {
  STRONG_BUY: 'badge-strong-buy',
  BUY: 'badge-buy',
  HOLD: 'badge-hold',
  SELL: 'badge-sell',
  STRONG_SELL: 'badge-strong-sell',
};

export function ActionBadge({ action }: { action: string }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-bold font-mono ${actionClasses[action] || 'bg-gray-600 text-white'}`}
    >
      {action}
    </span>
  );
}

// ── Score bar (mini gauge) ────────────────────────────────────────────

export function ScoreBar({ score, maxAbs = 0.5 }: { score: number | null; maxAbs?: number }) {
  if (score == null) return <div className="w-16 h-2 bg-terminal-border rounded" />;

  const pct = Math.min(Math.abs(score) / maxAbs, 1) * 100;
  const isPositive = score >= 0;

  return (
    <div className="w-16 h-2 bg-terminal-border rounded overflow-hidden">
      <div
        className={`h-full rounded transition-all ${isPositive ? 'score-bar-positive' : 'score-bar-negative'}`}
        style={{ width: `${pct}%`, marginLeft: isPositive ? 0 : `${100 - pct}%` }}
      />
    </div>
  );
}

// ── Sentiment badge (green/yellow/red) ────────────────────────────────

export function SentimentBadge({ value }: { value: number | null }) {
  if (value == null) return <span className="text-terminal-muted">—</span>;
  const color =
    value > 0.15 ? 'text-green-400' : value < -0.15 ? 'text-red-400' : 'text-yellow-400';
  return <span className={`font-mono text-xs ${color}`}>{value.toFixed(2)}</span>;
}

// ── Reason tags ───────────────────────────────────────────────────────

export function ReasonTags({ reasons }: { reasons: string[] }) {
  if (!reasons || reasons.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-1">
      {reasons.map((r) => (
        <span
          key={r}
          className="px-1.5 py-0.5 text-[10px] bg-terminal-border/50 text-terminal-muted rounded font-mono"
        >
          {r}
        </span>
      ))}
    </div>
  );
}
