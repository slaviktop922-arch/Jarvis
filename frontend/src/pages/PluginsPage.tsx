import { useCallback, useEffect, useState } from 'react';
import { Loader2, Power, CheckCircle2, AlertCircle, RefreshCw, GitBranch, ShieldCheck, Save, Trash2 } from 'lucide-react';
import { Youtube } from '../components/icons/Youtube';
import { apiFetch } from '../lib/api';

type PluginStatus = { name: string; available: boolean; enabled: boolean; skills_count: number; restart_required?: boolean; error?: string };
type GitHubRepository = { full_name: string; private: boolean; description: string; default_branch: string };
type GitHubStatus = { connected: boolean; repositories: string[]; permissions: Record<string, string> };

const scopes = [
  { id: 'read', label: 'Read repository' },
  { id: 'write', label: 'Create branches, commits and PRs' },
  { id: 'actions', label: 'Run workflows and inspect logs' },
] as const;

export function PluginsPage() {
  const [status, setStatus] = useState<PluginStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [github, setGithub] = useState<GitHubStatus | null>(null);
  const [availableRepos, setAvailableRepos] = useState<GitHubRepository[]>([]);
  const [selectedRepos, setSelectedRepos] = useState<string[]>([]);
  const [githubLoading, setGithubLoading] = useState(false);
  const [githubSaving, setGithubSaving] = useState(false);
  const [githubError, setGithubError] = useState('');
  const [githubMessage, setGithubMessage] = useState('');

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

  const refreshGitHub = useCallback(async () => {
    setGithubLoading(true);
    setGithubError('');
    try {
      const response = await apiFetch('/v1/plugins/github/status');
      if (!response.ok) throw new Error(`Server returned ${response.status}`);
      const data: GitHubStatus = await response.json();
      setGithub(data);
      setSelectedRepos(data.repositories || []);
      if (data.connected) {
        const reposResponse = await apiFetch('/v1/plugins/github/available-repositories');
        if (!reposResponse.ok) throw new Error(`Could not load GitHub repositories (${reposResponse.status})`);
        const repos = await reposResponse.json();
        setAvailableRepos(repos.repositories || []);
      } else {
        setAvailableRepos([]);
      }
    } catch (e) {
      setGithubError(e instanceof Error ? e.message : 'Could not load GitHub plugin');
    } finally {
      setGithubLoading(false);
    }
  }, []);

  useEffect(() => { void refresh(); void refreshGitHub(); }, [refresh, refreshGitHub]);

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

  const saveRepositories = async () => {
    setGithubSaving(true);
    setGithubError('');
    setGithubMessage('');
    try {
      const response = await apiFetch('/v1/plugins/github/repositories', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ repositories: selectedRepos }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || `Server returned ${response.status}`);
      setGithub((current) => current ? { ...current, repositories: payload.repositories } : current);
      setGithubMessage('Repository access list saved.');
    } catch (e) {
      setGithubError(e instanceof Error ? e.message : 'Could not save repository access');
    } finally {
      setGithubSaving(false);
    }
  };

  const setPermission = async (repository: string, scope: string, decision: string) => {
    setGithubError('');
    setGithubMessage('');
    try {
      const [owner, name] = repository.split('/');
      const response = await apiFetch(`/v1/plugins/github/permissions/${encodeURIComponent(owner)}/${encodeURIComponent(name)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope, decision }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || `Server returned ${response.status}`);
      setGithub((current) => {
        if (!current) return current;
        const permissions = { ...current.permissions };
        const key = `${repository}:${scope}`;
        if (decision === 'ask') delete permissions[key];
        else permissions[key] = decision;
        return { ...current, permissions };
      });
      setGithubMessage(`Permission updated for ${repository}.`);
    } catch (e) {
      setGithubError(e instanceof Error ? e.message : 'Could not update permission');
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
          <button onClick={() => { void refresh(); void refreshGitHub(); }} disabled={loading || saving || githubLoading} className="rounded-lg p-2" title="Refresh" style={{ color: 'var(--color-text-secondary)', background: 'var(--color-bg-secondary)' }}>
            <RefreshCw size={16} className={loading || githubLoading ? 'animate-spin' : ''} />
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

        <section className="mt-5 rounded-2xl p-5 md:p-6" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
          <div className="flex flex-wrap items-start gap-4">
            <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl" style={{ background: 'color-mix(in srgb, var(--color-accent) 14%, transparent)' }}>
              <GitBranch size={30} style={{ color: 'var(--color-text)' }} />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-semibold" style={{ color: 'var(--color-text)' }}>GitHub Repository Agent</h2>
                <span className="rounded-full px-2 py-0.5 text-xs" style={{ color: github?.connected ? 'var(--color-success)' : 'var(--color-warning)', background: 'var(--color-bg-tertiary)' }}>{github?.connected ? 'Connected' : 'Not connected'}</span>
              </div>
              <p className="mt-1 text-sm" style={{ color: 'var(--color-text-secondary)' }}>Choose exactly which repositories Jarvis may access. Permissions are stored separately for each repository and operation type.</p>
            </div>
          </div>

          {!githubLoading && !github?.connected && (
            <div className="mt-5 rounded-xl p-4 text-sm" style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text-secondary)' }}>
              Connect GitHub first in <strong>Data Sources → GitHub Notifications</strong>. The plugin reuses that connection and does not ask you to paste a second token.
            </div>
          )}

          {githubLoading && <div className="mt-5 flex items-center gap-2 text-sm" style={{ color: 'var(--color-text-secondary)' }}><Loader2 size={16} className="animate-spin" />Loading GitHub repositories…</div>}

          {github?.connected && !githubLoading && (
            <>
              <p className="mt-4 text-xs leading-relaxed" style={{ color: 'var(--color-text-tertiary)' }}>
                The connected token needs repository metadata and contents access, Issues read, Pull requests read/write, and Actions read/write. Jarvis still enforces this repository allowlist independently of the token.
              </p>
              <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>Allowed repositories</h3>
                <span className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>{selectedRepos.length} selected</span>
              </div>
              <div className="mt-3 max-h-72 space-y-2 overflow-y-auto rounded-xl p-3" style={{ background: 'var(--color-bg-tertiary)' }}>
                {availableRepos.map((repo) => (
                  <label key={repo.full_name} className="flex cursor-pointer items-start gap-3 rounded-lg p-2 hover:bg-black/5">
                    <input type="checkbox" className="mt-1" checked={selectedRepos.includes(repo.full_name.toLowerCase())} onChange={(event) => setSelectedRepos((current) => event.target.checked ? [...current, repo.full_name.toLowerCase()] : current.filter((item) => item !== repo.full_name.toLowerCase()))} />
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm font-medium" style={{ color: 'var(--color-text)' }}>{repo.full_name}</span>
                      <span className="block text-xs" style={{ color: 'var(--color-text-tertiary)' }}>{repo.private ? 'Private' : 'Public'} · default branch: {repo.default_branch}{repo.description ? ` · ${repo.description}` : ''}</span>
                    </span>
                  </label>
                ))}
                {availableRepos.length === 0 && <p className="p-2 text-sm" style={{ color: 'var(--color-text-secondary)' }}>No repositories were returned for this GitHub account.</p>}
              </div>
              <div className="mt-3 flex justify-end">
                <button onClick={() => void saveRepositories()} disabled={githubSaving} className="flex items-center gap-2 rounded-xl px-4 py-2.5 text-sm font-medium disabled:opacity-50" style={{ background: 'var(--color-accent)', color: 'white' }}>
                  {githubSaving ? <Loader2 size={16} className="animate-spin" /> : <Save size={16} />} Save repository access
                </button>
              </div>

              {github.repositories.length > 0 && (
                <div className="mt-6">
                  <div className="mb-3 flex items-center gap-2"><ShieldCheck size={17} style={{ color: 'var(--color-accent)' }} /><h3 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>Per-repository permissions</h3></div>
                  <div className="space-y-3">
                    {github.repositories.map((repository) => (
                      <div key={repository} className="rounded-xl p-3" style={{ background: 'var(--color-bg-tertiary)' }}>
                        <div className="mb-3 flex items-center justify-between gap-2">
                          <span className="text-sm font-medium" style={{ color: 'var(--color-text)' }}>{repository}</span>
                          <button onClick={() => setSelectedRepos((current) => current.filter((item) => item !== repository))} title="Remove from selected list" className="rounded-lg p-1.5" style={{ color: 'var(--color-text-tertiary)' }}><Trash2 size={15} /></button>
                        </div>
                        <div className="grid gap-2 sm:grid-cols-3">
                          {scopes.map((scope) => (
                            <label key={scope.id} className="min-w-0 text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                              <span className="mb-1 block">{scope.label}</span>
                              <select value={github.permissions[`${repository}:${scope.id}`] || 'ask'} onChange={(event) => void setPermission(repository, scope.id, event.target.value)} className="w-full rounded-lg border px-2 py-2 text-xs" style={{ background: 'var(--color-bg)', color: 'var(--color-text)', borderColor: 'var(--color-border)' }}>
                                <option value="ask">Ask every time</option>
                                <option value="always">Always allow</option>
                                <option value="deny">Always deny</option>
                              </select>
                            </label>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              <p className="mt-4 text-xs leading-relaxed" style={{ color: 'var(--color-text-tertiary)' }}>High-impact operations such as merging into main or deleting a repository must always request a separate confirmation, even when access is remembered.</p>
            </>
          )}
          {githubMessage && <p role="status" className="mt-3 text-sm" style={{ color: 'var(--color-success)' }}>{githubMessage}</p>}
          {githubError && <div role="alert" className="mt-3 flex items-center gap-2 rounded-lg p-3 text-sm" style={{ color: 'var(--color-error)', background: 'color-mix(in srgb, var(--color-error) 8%, transparent)' }}><AlertCircle size={16} />{githubError}</div>}
        </section>

        {loading && !status && <div className="mt-4 flex items-center gap-2 text-sm" style={{ color: 'var(--color-text-secondary)' }}><Loader2 size={15} className="animate-spin" />Checking plugin…</div>}
        {error && <div role="alert" className="mt-4 flex items-center gap-2 rounded-lg p-3 text-sm" style={{ color: 'var(--color-error)', background: 'color-mix(in srgb, var(--color-error) 8%, transparent)' }}><AlertCircle size={16} />{error}</div>}
        {status && !status.available && !loading && <p className="mt-3 text-sm" style={{ color: 'var(--color-warning)' }}>The bundled plugin files are missing from this server build. Rebuild and deploy Jarvis with the plugin patch.</p>}
      </div>
    </div>
  );
}
