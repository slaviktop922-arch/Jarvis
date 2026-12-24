import { useCallback, useEffect, useState } from 'react';
import { Loader2, Power, CheckCircle2, AlertCircle, RefreshCw } from 'lucide-react';
import { Youtube } from '../components/icons/Youtube';
import { apiFetch } from '../lib/api';

type PluginStatus = { name: string; available: boolean; enabled: boolean; skills_count: number; restart_required?: boolean; error?: string };

export function PluginsPage() {
  const [status, setStatus] = useState<PluginStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const response = await apiFetch('/v1/skills/plugins/youtube-agent');
      if (!response.ok) throw new Error(`Server returned ${response.status}`);
      setStatus(await response.json());
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load plugin status');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  const toggle = async () => {
    if (!status || saving) return;
    setSaving(true);
    setError('');
    try {
      const response = await apiFetch('/v1/skills/plugins/youtube-agent', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !status.enabled }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || `Server returned ${response.status}`);
      setStatus((current) => current ? { ...current, ...payload, available: true } : payload);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not update plugin');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex-1 overflow-y-auto px-5 py-8 md:px-8">
      <div className="mx-auto w-full max-w-4xl">
        <div className="mb-6 flex items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold" style={{ color: 'var(--color-text)' }}>Plugins</h1>
            <p className="mt-1 text-sm" style={{ color: 'var(--color-text-secondary)' }}>Built-in extensions for Jarvis.</p>
          </div>
          <button onClick={() => void refresh()} disabled={loading || saving} className="rounded-lg p-2" title="Refresh" style={{ color: 'var(--color-text-secondary)', background: 'var(--color-bg-secondary)' }}>
            <RefreshCw size={16} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>

        <section className="rounded-2xl p-5 md:p-6" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
          <div className="flex flex-wrap items-start gap-4">
            <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl" style={{ background: 'rgba(255,0,0,.12)' }}>
              <Youtube size={32} color="#ff3030" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-semibold" style={{ color: 'var(--color-text)' }}>YouTube Agent</h2>
                {status?.enabled && <span className="rounded-full px-2 py-0.5 text-xs" style={{ color: 'var(--color-success)', background: 'color-mix(in srgb, var(--color-success) 12%, transparent)' }}>Enabled</span>}
                {status && !status.enabled && <span className="rounded-full px-2 py-0.5 text-xs" style={{ color: 'var(--color-text-secondary)', background: 'var(--color-bg-tertiary)' }}>Disabled</span>}
              </div>
              <p className="mt-1 text-sm" style={{ color: 'var(--color-text-secondary)' }}>Search YouTube videos, retrieve public video details, and share validated video links in text and voice chat.</p>
              <p className="mt-3 text-xs" style={{ color: 'var(--color-text-tertiary)' }}>{status?.enabled ? `${status.skills_count} bundled skill available in Jarvis` : '1 bundled skill available'}</p>
            </div>
            <button onClick={() => void toggle()} disabled={!status?.available || loading || saving} className="flex min-w-32 items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-sm font-medium disabled:opacity-50" style={{ background: status?.enabled ? 'var(--color-bg-tertiary)' : 'var(--color-accent)', color: status?.enabled ? 'var(--color-text)' : 'white' }}>
              {saving ? <Loader2 size={16} className="animate-spin" /> : <Power size={16} />}
              {saving ? 'Saving…' : status?.enabled ? 'Disable' : 'Enable'}
            </button>
          </div>
          <div className="mt-5 grid gap-3 sm:grid-cols-2">
            {['Search videos by topic or title', 'Public title and channel details', 'Validated links to videos and Shorts', 'Russian and English voice requests'].map((item) => (
              <div key={item} className="flex items-center gap-2 text-sm" style={{ color: 'var(--color-text-secondary)' }}><CheckCircle2 size={15} style={{ color: 'var(--color-accent)' }} />{item}</div>
            ))}
          </div>
          <p className="mt-5 text-xs leading-relaxed" style={{ color: 'var(--color-text-tertiary)' }}>Search, public video details and canonical links work in text and voice chat. The plugin does not publish videos or send comments automatically.</p>
          {status?.restart_required && <p role="status" className="mt-3 rounded-lg p-3 text-sm" style={{ color: 'var(--color-warning)', background: 'color-mix(in srgb, var(--color-warning) 10%, transparent)' }}>Настройка сохранена. Перезапусти сервер Jarvis, чтобы новые инструменты появились в обычном и голосовом чате.</p>}
        </section>
        {loading && !status && <div className="mt-4 flex items-center gap-2 text-sm" style={{ color: 'var(--color-text-secondary)' }}><Loader2 size={15} className="animate-spin" />Checking plugin…</div>}
        {error && <div role="alert" className="mt-4 flex items-center gap-2 rounded-lg p-3 text-sm" style={{ color: 'var(--color-error)', background: 'color-mix(in srgb, var(--color-error) 8%, transparent)' }}><AlertCircle size={16} />{error}</div>}
        {status && !status.available && !loading && <p className="mt-3 text-sm" style={{ color: 'var(--color-warning)' }}>The bundled plugin files are missing from this server build. Rebuild and deploy Jarvis with the plugin patch.</p>}
      </div>
    </div>
  );
}
