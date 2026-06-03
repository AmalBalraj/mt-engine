import type {
  Decision,
  TickerState,
  HealthResponse,
  ScoredPost,
  TrendingTicker,
  MarketSnapshot,
  EngineConfig,
} from './types';

const BASE = '/api';

async function fetchJSON<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}: ${res.statusText}`);
  }
  return res.json();
}

export async function getDecisions(count = 100): Promise<Decision[]> {
  return fetchJSON<Decision[]>(`${BASE}/decisions?count=${count}`);
}

export async function getBlockedDecisions(count = 50): Promise<Decision[]> {
  return fetchJSON<Decision[]>(`${BASE}/decisions/blocked?count=${count}`);
}

export async function getTickerDecisions(
  ticker: string,
  count = 50
): Promise<Decision[]> {
  return fetchJSON<Decision[]>(
    `${BASE}/decisions/${encodeURIComponent(ticker)}?count=${count}`
  );
}

export async function getTickers(): Promise<TickerState[]> {
  return fetchJSON<TickerState[]>(`${BASE}/tickers`);
}

export async function getTicker(ticker: string): Promise<TickerState> {
  return fetchJSON<TickerState>(
    `${BASE}/tickers/${encodeURIComponent(ticker)}`
  );
}

export async function getTickerHistory(
  ticker: string,
  count = 200
): Promise<MarketSnapshot[]> {
  return fetchJSON<MarketSnapshot[]>(
    `${BASE}/tickers/${encodeURIComponent(ticker)}/history?count=${count}`
  );
}

export async function getSocialFeed(
  count = 50,
  source = ''
): Promise<ScoredPost[]> {
  const params = new URLSearchParams({ count: String(count) });
  if (source) params.set('source', source);
  return fetchJSON<ScoredPost[]>(`${BASE}/feed?${params}`);
}

export async function getTrending(
  minZscore = 0,
  limit = 20
): Promise<TrendingTicker[]> {
  return fetchJSON<TrendingTicker[]>(
    `${BASE}/trending?min_zscore=${minZscore}&limit=${limit}`
  );
}

export async function getHealth(): Promise<HealthResponse> {
  return fetchJSON<HealthResponse>(`${BASE}/health`);
}

export async function getConfig(): Promise<EngineConfig> {
  return fetchJSON<EngineConfig>(`${BASE}/config`);
}
