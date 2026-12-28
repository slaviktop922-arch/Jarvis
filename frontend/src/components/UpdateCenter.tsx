import React, { useCallback, useEffect, useState } from 'react';
import { Download, RefreshCw, RotateCw } from 'lucide-react';
import { apiFetch } from '../lib/api';

type Release = {
  tag: string;
  name: string;
  body: string;
  prerelease: boolean;
  published_at: string | null;
  url: string;
  assets: Array<{ name: string; size: number; url: string }>;
};

type UpdateInfo = {
  current_version: string;
  latest: Release | null;
  releases: Release[];
  web_updates: 'automatic';
  checked_at: number;
};

function formatDate(value: string | null): string {
  if (!value) return 'Date unavailable';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? 'Date unavailable' : date.toLocaleString();
}

export function UpdateCenter() {
  const [info, setInfo] = useState<UpdateInfo | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [refreshed, setRefreshed] = useState(false);

  const check = useCallback(async () => {
    setLoading(true);
    setError('');
    setRefreshed(false);
    try {
      const response = await apiFetch('/api/update-center', {
        credentials: 'include',
        cache: 'no-store',
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail || 'Could not check for updates.');
      }
      setInfo(await response.json() as UpdateInfo);
      setRefreshed(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void check(); }, [check]);

  const isTauri = typeof window !== 'undefined' && !!(window as any).__TAURI_INTERNALS__;

  const checkDesktopUpdater = async () => {
    try {
      const { check: checkNativeUpdate } = await import('@tauri-apps/plugin-updater');
      const update = await checkNativeUpdate();
      if (update) {
        setError('A desktop update is available. The desktop updater banner will offer the download.');
      } else {
        setError('');
        setRefreshed(true);
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Desktop updater is unavailable.');
    }
  };

  return (
    <section className="rounded-xl border p-4 space-y-3"
      style={{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }}>
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h3 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>Update Center</h3>
          <p className="text-xs mt-0.5" style={{ color: 'var(--color-text-tertiary)' }}>
            Check published releases and review what changed.
          </p>
        </div>
        <button type="button" onClick={() => void check()} disabled={loading}
          className="inline-flex items-center gap-1.5 text-xs px-3 py-2 rounded-lg border disabled:opacity-50"
          style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-secondary)' }}>
          <RefreshCw size={13} className={loading ? 'animate-spin' : ''} /> Check now
        </button>
      </div>

      {info && (
        <>
          <div className="grid gap-2 sm:grid-cols-2">
            <div className="rounded-lg p-3" style={{ background: 'var(--color-bg)' }}>
              <span className="block text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>Installed backend version</span>
              <strong className="text-sm" style={{ color: 'var(--color-text)' }}>{info.current_version}</strong>
            </div>
            <div className="rounded-lg p-3" style={{ background: 'var(--color-bg)' }}>
              <span className="block text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>Latest published release</span>
              <strong className="text-sm" style={{ color: 'var(--color-text)' }}>{info.latest?.tag || 'No release published'}</strong>
            </div>
          </div>
          {info.latest && (
            <div className="rounded-lg border p-3 space-y-2"
              style={{ borderColor: 'var(--color-border)', background: 'var(--color-bg)' }}>
              <div className="flex items-center flex-wrap gap-2">
                <strong className="text-sm" style={{ color: 'var(--color-text)' }}>{info.latest.name}</strong>
                {info.latest.prerelease && <span className="text-[10px] rounded px-1.5 py-0.5" style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text-secondary)' }}>Preview</span>}
              </div>
              <p className="text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>Published {formatDate(info.latest.published_at)}</p>
              {info.latest.body && (
                <pre className="text-xs whitespace-pre-wrap break-words max-h-52 overflow-auto"
                  style={{ color: 'var(--color-text-secondary)', fontFamily: 'inherit' }}>{info.latest.body}</pre>
              )}
              {info.latest.assets.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {info.latest.assets.map(asset => (
                    <a key={asset.name} href={asset.url}
                      className="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs"
                      style={{ borderColor: 'var(--color-border)', color: 'var(--color-accent)' }}>
                      <Download size={13} /> {asset.name}
                    </a>
                  ))}
                </div>
              )}
            </div>
          )}
        </>
      )}

      {refreshed && <p role="status" className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>Release information is up to date.</p>}
      {error && <p role="alert" className="text-xs break-words" style={{ color: 'var(--color-error)' }}>{error}</p>}

      <div className="flex items-start gap-2 text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
        <RotateCw size={14} className="mt-0.5 shrink-0" />
        {isTauri
          ? 'Desktop builds are installed through the built-in updater. Web deployments update automatically when the website is redeployed.'
          : 'The website updates automatically after a new deployment. Reload the page to activate the currently deployed version.'}
      </div>
      <div className="flex flex-wrap gap-2">
        {isTauri ? (
          <button type="button" onClick={() => void checkDesktopUpdater()}
            className="rounded-lg px-3 py-2 text-xs"
            style={{ background: 'var(--color-accent)', color: '#fff' }}>Check desktop updater</button>
        ) : (
          <button type="button" onClick={() => window.location.reload()}
            className="rounded-lg px-3 py-2 text-xs"
            style={{ background: 'var(--color-accent)', color: '#fff' }}>Reload web app</button>
        )}
      </div>
    </section>
  );
}
