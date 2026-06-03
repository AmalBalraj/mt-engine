import type { HealthResponse } from '../lib/types';
import { Activity, CheckCircle, XCircle, AlertTriangle } from 'lucide-react';

interface Props {
  health: HealthResponse | null;
}

export default function HealthBar({ health }: Props) {
  if (!health) {
    return (
      <div className="flex items-center gap-2 text-terminal-muted text-sm">
        <Activity size={14} className="animate-pulse" />
        <span>Checking engine...</span>
      </div>
    );
  }

  const components = Object.entries(health.components);
  const running = components.filter(
    ([_, c]) => c.status === 'running'
  ).length;
  const degraded = components.filter(
    ([_, c]) => c.status === 'stale'
  ).length;
  const down = components.length - running - degraded;

  const statusIcon =
    health.status === 'healthy' ? (
      <CheckCircle size={14} className="text-green-500" />
    ) : health.status === 'degraded' ? (
      <AlertTriangle size={14} className="text-yellow-500" />
    ) : (
      <XCircle size={14} className="text-red-500" />
    );

  const statusColor =
    health.status === 'healthy'
      ? 'text-green-500'
      : health.status === 'degraded'
      ? 'text-yellow-500'
      : 'text-red-500';

  return (
    <div className="flex items-center gap-3 text-xs">
      {statusIcon}
      <span className={statusColor}>{health.status.toUpperCase()}</span>
      <span className="text-terminal-muted">
        {running}r {degraded > 0 ? `${degraded}d ` : ''}
        {down > 0 ? `${down}x ` : ''}
        ({components.length} comp)
      </span>
    </div>
  );
}
