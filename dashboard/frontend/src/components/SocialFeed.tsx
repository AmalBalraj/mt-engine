import { useEffect, useState } from 'react';
import type { ScoredPost } from '../lib/types';
import { getSocialFeed } from '../lib/api';
import { SentimentBadge } from './ui';
import { MessageSquare, Twitter, Globe, Filter } from 'lucide-react';

const sourceIcons: Record<string, React.ReactNode> = {
  twitter: <Twitter size={12} />,
  reddit: <Globe size={12} />,
  telegram: <MessageSquare size={12} />,
};

const sourceColors: Record<string, string> = {
  twitter: 'text-blue-400',
  reddit: 'text-orange-400',
  telegram: 'text-sky-400',
};

export default function SocialFeed() {
  const [posts, setPosts] = useState<ScoredPost[]>([]);
  const [loading, setLoading] = useState(true);
  const [sourceFilter, setSourceFilter] = useState('');

  useEffect(() => {
    fetchPosts();
    const interval = setInterval(fetchPosts, 15000);
    return () => clearInterval(interval);
  }, [sourceFilter]);

  const fetchPosts = () => {
    getSocialFeed(50, sourceFilter)
      .then(setPosts)
      .catch(console.error)
      .finally(() => setLoading(false));
  };

  if (loading) {
    return (
      <div className="p-8 text-center text-terminal-muted">
        Loading social feed...
      </div>
    );
  }

  return (
    <div className="p-2">
      <div className="mb-3 px-2 flex items-center gap-2">
        <MessageSquare size={16} className="text-terminal-accent" />
        <span className="text-sm font-semibold text-terminal-text">
          Live Social Feed
        </span>
        <div className="flex gap-1 ml-4">
          {['', 'twitter', 'reddit', 'telegram'].map((src) => (
            <button
              key={src || 'all'}
              onClick={() => setSourceFilter(src)}
              className={`px-2 py-0.5 text-[11px] rounded font-mono transition-colors flex items-center gap-1 ${
                sourceFilter === src
                  ? 'bg-terminal-accent text-white'
                  : 'bg-terminal-panel text-terminal-muted hover:text-terminal-text'
              }`}
            >
              {src ? (
                <>
                  <span className={sourceColors[src]}>{sourceIcons[src]}</span>
                  {src}
                </>
              ) : (
                'All'
              )}
            </button>
          ))}
        </div>
      </div>

      {posts.length === 0 ? (
        <div className="p-8 text-center text-terminal-muted">
          No scored posts yet. Waiting for social data...
        </div>
      ) : (
        <div className="space-y-1">
          {posts.map((post) => (
            <div
              key={post.post_id}
              className="border border-terminal-border/30 bg-terminal-panel/30 rounded px-3 py-2 hover:bg-terminal-panel/50 transition-colors"
            >
              <div className="flex items-center gap-2 mb-1">
                <span className={sourceColors[post.source] || 'text-terminal-muted'}>
                  {sourceIcons[post.source] || post.source}
                </span>
                <span className="text-[10px] text-terminal-muted uppercase">
                  {post.source}
                </span>
                <SentimentBadge value={post.sentiment} />
                <span className="text-[10px] text-terminal-muted">
                  conf: {post.confidence.toFixed(2)} ({post.model_used})
                </span>
                {post.tickers?.length > 0 && (
                  <div className="flex gap-1 ml-auto">
                    {post.tickers.map((t) => (
                      <span
                        key={t}
                        className="px-1.5 py-0.5 rounded text-[10px] bg-terminal-accent/20 text-terminal-accent font-mono"
                      >
                        {t}
                      </span>
                    ))}
                  </div>
                )}
              </div>
              {post.text_snippet && (
                <p className="text-xs text-terminal-text leading-relaxed line-clamp-2">
                  {post.text_snippet}
                </p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
