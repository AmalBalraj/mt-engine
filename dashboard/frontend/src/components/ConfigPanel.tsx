import type { EngineConfig } from '../lib/types';
import { Settings, Scale, Shield } from 'lucide-react';

interface Props {
  config: EngineConfig | null;
}

export default function ConfigPanel({ config }: Props) {
  if (!config) {
    return (
      <div className="p-8 text-center text-terminal-muted">
        Loading config...
      </div>
    );
  }

  const { weights, risk, thresholds } = config;

  return (
    <div className="p-4 max-w-2xl">
      <div className="space-y-4">
        {/* Thresholds */}
        <section className="bg-terminal-panel border border-terminal-border rounded-lg p-4">
          <h3 className="text-sm font-semibold text-terminal-text mb-3 flex items-center gap-2">
            <Scale size={14} className="text-terminal-accent" />
            Decision Thresholds
          </h3>
          <div className="grid grid-cols-2 gap-2 text-xs font-mono">
            <div className="flex justify-between">
              <span className="text-terminal-muted">BUY</span>
              <span className="text-green-400">≥ {thresholds.buy_threshold}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">STRONG BUY</span>
              <span className="text-green-400">≥ {thresholds.strong_buy_threshold}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">SELL</span>
              <span className="text-red-400">≤ {thresholds.sell_threshold}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">STRONG SELL</span>
              <span className="text-red-400">≤ {thresholds.strong_sell_threshold}</span>
            </div>
          </div>
        </section>

        {/* Scoring weights */}
        <section className="bg-terminal-panel border border-terminal-border rounded-lg p-4">
          <h3 className="text-sm font-semibold text-terminal-text mb-3 flex items-center gap-2">
            <Settings size={14} className="text-terminal-accent" />
            Scoring Weights (mid-cap profile)
          </h3>
          <div className="space-y-2 text-xs font-mono">
            {Object.entries(weights).map(([key, val]) => (
              <div key={key} className="flex items-center gap-2">
                <span className="w-28 text-terminal-muted capitalize">
                  {key.replace(/_/g, ' ')}
                </span>
                <div className="flex-1 h-2 bg-terminal-border rounded overflow-hidden">
                  <div
                    className="h-full bg-terminal-accent rounded"
                    style={{ width: `${(val / 0.5) * 100}%` }}
                  />
                </div>
                <span className="w-8 text-right">{val.toFixed(2)}</span>
              </div>
            ))}
          </div>
        </section>

        {/* Risk gates */}
        <section className="bg-terminal-panel border border-terminal-border rounded-lg p-4">
          <h3 className="text-sm font-semibold text-terminal-text mb-3 flex items-center gap-2">
            <Shield size={14} className="text-terminal-accent" />
            Risk Gates
          </h3>
          <div className="grid grid-cols-2 gap-2 text-xs font-mono">
            <div className="flex justify-between">
              <span className="text-terminal-muted">Min Liquidity</span>
              <span>${risk.min_liquidity_usd?.toLocaleString()}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">Cooldown</span>
              <span>{risk.cooldown_minutes} min</span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">Daily Cap</span>
              <span>{risk.max_daily_decisions_per_ticker}/ticker</span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">Max Price Gap</span>
              <span>{risk.max_price_gap_pct}%</span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">Max Staleness</span>
              <span>{risk.max_market_staleness_seconds}s</span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">Scorer Cadence</span>
              <span>{config.scorer_cadence_seconds}s</span>
            </div>
          </div>
        </section>

        {/* Feature toggles */}
        <section className="bg-terminal-panel border border-terminal-border rounded-lg p-4">
          <h3 className="text-sm font-semibold text-terminal-text mb-3">
            Feature Toggles
          </h3>
          <div className="grid grid-cols-2 gap-2 text-xs font-mono">
            <div className="flex justify-between">
              <span className="text-terminal-muted">FinBERT</span>
              <span className={config.finbert_enabled ? 'text-green-400' : 'text-red-400'}>
                {config.finbert_enabled ? 'ON' : 'OFF'}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">LLM Escalation</span>
              <span className={config.llm_escalation_enabled ? 'text-green-400' : 'text-red-400'}>
                {config.llm_escalation_enabled ? 'ON' : 'OFF'}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-terminal-muted">Manipulation Detector</span>
              <span className={config.manipulation_enabled ? 'text-green-400' : 'text-red-400'}>
                {config.manipulation_enabled ? 'ON' : 'OFF'}
              </span>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
