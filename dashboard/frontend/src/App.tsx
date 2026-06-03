import { useState, useEffect, useCallback } from 'react';
import type { Decision, TickerState, HealthResponse, EngineConfig } from './lib/types';
import { getDecisions, getTickers, getHealth, getConfig, getTickerDecisions, getTickerHistory } from './lib/api';
import { useWebSocket } from './hooks/useWebSocket';
import HealthBar from './components/HealthBar';
import DecisionStream from './components/DecisionStream';
import TickerGrid from './components/TickerGrid';
import TickerDetail from './components/TickerDetail';
import BlockedDecisions from './components/BlockedDecisions';
import TrendingPanel from './components/TrendingPanel';
import SocialFeed from './components/SocialFeed';
import ConfigPanel from './components/ConfigPanel';

type Tab = 'decisions' | 'grid' | 'blocked' | 'trending' | 'feed' | 'config';

function App() {
  const [activeTab, setActiveTab] = useState<Tab>('decisions');
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [tickers, setTickers] = useState<TickerState[]>([]);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [config, setConfig] = useState<EngineConfig | null>(null);
  const [selectedTicker, setSelectedTicker] = useState<string | null>(null);
  const [tickerDecisions, setTickerDecisions] = useState<Decision[]>([]);

  // Initial data load
  useEffect(() => {
    getDecisions(100).then(setDecisions).catch(console.error);
    getTickers().then(setTickers).catch(console.error);
    getHealth().then(setHealth).catch(console.error);
    getConfig().then(setConfig).catch(console.error);
  }, []);

  // Poll health and tickers periodically
  useEffect(() => {
    const interval = setInterval(() => {
      getHealth().then(setHealth).catch(() => {});
      getTickers().then(setTickers).catch(() => {});
    }, 10000);
    return () => clearInterval(interval);
  }, []);

  // Live WebSocket for decisions
  const handleWsMessage = useCallback((decision: Decision) => {
    setDecisions((prev) => {
      // deduplicate by id
      const exists = prev.some((d) => d.id === decision.id);
      if (exists) return prev;
      return [decision, ...prev].slice(0, 200);
    });
  }, []);
  const { connected: wsConnected } = useWebSocket(handleWsMessage);

  // Ticker detail selection
  const handleTickerClick = useCallback((ticker: string) => {
    setSelectedTicker(ticker);
    getTickerDecisions(ticker, 50).then(setTickerDecisions).catch(() => {});
  }, []);

  const tabs: { id: Tab; label: string; count?: number }[] = [
    { id: 'decisions', label: 'Decisions', count: decisions.length },
    { id: 'grid', label: 'Ticker Grid', count: tickers.length },
    { id: 'blocked', label: 'Blocked' },
    { id: 'trending', label: 'Trending' },
    { id: 'feed', label: 'Social Feed' },
    { id: 'config', label: 'Config' },
  ];

  return (
    <div className="min-h-screen bg-terminal-bg flex flex-col">
      {/* Header */}
      <header className="border-b border-terminal-border bg-terminal-panel px-4 py-2 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-3">
          <h1 className="text-lg font-bold text-terminal-accent font-mono">
            mt-engine
          </h1>
          <span className="text-terminal-muted text-sm">dashboard</span>
          <span
            className={`w-2 h-2 rounded-full ${
              wsConnected ? 'bg-green-500' : 'bg-red-500'
            }`}
            title={wsConnected ? 'Live' : 'Disconnected'}
          />
        </div>
        <HealthBar health={health} />
      </header>

      {/* Tab bar */}
      <nav className="border-b border-terminal-border bg-terminal-panel px-4 flex gap-0 shrink-0 overflow-x-auto">
        {tabs.map((tab) => (
          <button
            key={tab.id}
            onClick={() => setActiveTab(tab.id)}
            className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ${
              activeTab === tab.id
                ? 'border-terminal-accent text-terminal-accent'
                : 'border-transparent text-terminal-muted hover:text-terminal-text'
            }`}
          >
            {tab.label}
            {tab.count !== undefined && (
              <span className="ml-1.5 text-xs text-terminal-muted">
                ({tab.count})
              </span>
            )}
          </button>
        ))}
      </nav>

      {/* Main content */}
      <main className="flex-1 overflow-auto">
        {activeTab === 'decisions' && <DecisionStream decisions={decisions} onTickerClick={handleTickerClick} />}
        {activeTab === 'grid' && <TickerGrid tickers={tickers} onTickerClick={handleTickerClick} />}
        {activeTab === 'blocked' && <BlockedDecisions onTickerClick={handleTickerClick} />}
        {activeTab === 'trending' && <TrendingPanel onTickerClick={handleTickerClick} />}
        {activeTab === 'feed' && <SocialFeed />}
        {activeTab === 'config' && <ConfigPanel config={config} />}
      </main>

      {/* Ticker detail modal/slideout */}
      {selectedTicker && (
        <TickerDetail
          ticker={selectedTicker}
          decisions={tickerDecisions}
          onClose={() => setSelectedTicker(null)}
        />
      )}

      {/* Footer */}
      <footer className="border-t border-terminal-border bg-terminal-panel px-4 py-1 text-xs text-terminal-muted flex justify-between shrink-0">
        <span>
          {tickers.length > 0 ? `${tickers.filter(t => t.last_decision).length} active tickers` : 'Loading...'}
        </span>
        <span>
          {health ? `Engine: ${health.status}` : 'Checking...'}
        </span>
      </footer>
    </div>
  );
}

export default App;
