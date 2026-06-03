// ── Types matching the backend API responses ────────────────────────────

export interface ScoreComponents {
  sentiment_signal: number;
  velocity_signal: number;
  price_momentum_signal: number;
  confluence_bonus: number;
  manipulation_penalty: number;
  raw_score_before_clip: number;
}

export interface DecisionContext {
  social_post_count_15m: number;
  avg_sentiment_15m: number;
  sentiment_avg_5m: number;
  sentiment_avg_1h: number;
  sentiment_momentum_5m: number;
  mention_count_5m: number;
  mention_count_1h: number;
  latest_price_usd: number | null;
  price_change_5m: number | null;
  liquidity_usd: number | null;
  volume_24h: number | null;
  source_breakdown: Record<string, number>;
}

export interface RiskGateResult {
  passed: boolean;
  checks_run: string[];
  checks_failed: string[];
}

export interface Decision {
  id: string;
  ticker: string;
  timestamp: string;
  action: 'STRONG_BUY' | 'BUY' | 'HOLD' | 'SELL' | 'STRONG_SELL';
  confidence: number;
  composite_score: number;
  components: ScoreComponents;
  context: DecisionContext;
  reasons: string[];
  risk_gate: RiskGateResult;
  stream_id?: string;
}

export interface TickerState {
  ticker: string;
  composite_score: number | null;
  last_decision: string | null;
  last_decision_at: string | null;
  latest_price_usd: number | null;
  price_change_5m: number | null;
  price_change_1h: number | null;
  price_change_24h: number | null;
  liquidity_usd: number | null;
  volume_24h: number | null;
  buy_sell_ratio: number | null;
  market_updated_at: string | null;
  sentiment_avg_5m: number | null;
  sentiment_avg_15m: number | null;
  sentiment_avg_1h: number | null;
  sentiment_momentum_5m: number | null;
  mention_count_5m: number | null;
  mention_count_15m: number | null;
  mention_count_1h: number | null;
  velocity_zscore: number | null;
  source_breakdown_5m: Record<string, number> | null;
  source_sentiment_5m: Record<string, number> | null;
  name: string | null;
  market_cap_usd: number | null;
  mint_address: string | null;
}

export interface ComponentHealth {
  status: string;
  last_heartbeat_age_seconds: number | null;
  details: Record<string, unknown>;
}

export interface HealthResponse {
  status: string;
  components: Record<string, ComponentHealth>;
  uptime_seconds: number | null;
}

export interface ScoredPost {
  post_id: string;
  tickers: string[];
  sentiment: number;
  confidence: number;
  model_used: string;
  source: string;
  text_snippet: string | null;
  timestamp: string | null;
}

export interface TrendingTicker {
  ticker: string;
  mention_count: number;
  mentions_per_minute: number;
  zscore: number;
  window_counts: Record<string, number>;
  sources: Record<string, number>;
}

export interface MarketSnapshot {
  timestamp: string;
  price_usd: number | null;
  volume_24h: number | null;
  liquidity_usd: number | null;
  market_cap: number | null;
}

export interface EngineConfig {
  weights: Record<string, number>;
  risk: Record<string, number>;
  thresholds: Record<string, number>;
  scorer_cadence_seconds: number;
  finbert_enabled: boolean;
  llm_escalation_enabled: boolean;
  manipulation_enabled: boolean;
}
