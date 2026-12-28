import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Cloud, Download, HardDrive, RefreshCw, Search, Trash2 } from 'lucide-react';
import {
  fetchOfflineModelFiles,
  offlineModelDownloadUrl,
  searchOfflineModels,
  type OfflineModelFile,
  type OfflineModelSummary,
} from '../lib/offline-model-catalog';
import { apiFetch } from '../lib/api';

type StoredModel = {
  id: string;
  model_id: string;
  file_name: string;
  size_bytes: number;
  status: 'pending' | 'ready';
  created_at: string;
};

type Quota = {
  limit_bytes: number;
  used_bytes: number;
  available_bytes: number;
  files: StoredModel[];
};

const GIB = 1024 ** 3;

function formatBytes(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  const exponent = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  return (value / 1024 ** exponent).toFixed(exponent >= 2 ? 2 : 0) + ' ' + units[exponent];
}

async function readError(response: Response): Promise<string> {
  const body = await response.json().catch(() => null);
  return body?.detail || body?.message || 'Cloud storage request failed.';
}

export function CloudModelLibrary() {
  const [query, setQuery] = useState('');
  const [models, setModels] = useState<OfflineModelSummary[]>([]);
  const [selected, setSelected] = useState('');
  const [files, setFiles] = useState<OfflineModelFile[]>([]);
  const [selectedFile, setSelectedFile] = useState('');
  const [quota, setQuota] = useState<Quota | null>(null);
  const [loading, setLoading] = useState(false);
  const [searching, setSearching] = useState(false);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [busyFile, setBusyFile] = useState('');
  const [deletingId, setDeletingId] = useState('');
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const refreshQuota = useCallback(async () => {
    setLoading(true);
    try {
      const response = await apiFetch('/api/cloud-storage/quota', { credentials: 'include', cache: 'no-store' });
      if (!response.ok) throw new Error(await readError(response));
      setQuota(await response.json() as Quota);
      setError('');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void refreshQuota(); }, [refreshQuota]);

  const storedKeys = useMemo(
    () => new Set((quota?.files || []).filter(f => f.status === 'ready').map(f => f.model_id + '|' + f.file_name)),
    [quota],
  );

  const selectedFileInfo = files.find(file => file.name === selectedFile);
  const selectedFileTooLargeForQuota = !!selectedFileInfo
    && typeof selectedFileInfo.size === 'number'
    && quota !== null
    && selectedFileInfo.size > quota.available_bytes;

  const search = async () => {
    setSearching(true);
    setError('');
    setMessage('');
    try {
      const results = await searchOfflineModels(query, 20);
      setModels(results);
      setSelected('');
      setFiles([]);
      setSelectedFile('');
      if (!results.length) setMessage('No public GGUF models found.');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSearching(false);
    }
  };

  const chooseModel = async (modelId: string) => {
    setSelected(modelId);
    setFiles([]);
    setSelectedFile('');
    setLoadingFiles(true);
    setError('');
    try {
      const result = await fetchOfflineModelFiles(modelId);
      setFiles(result);
      setSelectedFile(result.find(file => file.size && file.size > 0)?.name || '');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoadingFiles(false);
    }
  };

  const download = async () => {
    if (!selected || !selectedFile) return;
    setBusyFile(selected + '|' + selectedFile);
    setError('');
    setMessage('Downloading the verified model file to your private cloud storage. Keep this page open.');
    try {
      // Validate the browser-side path too; the server independently verifies
      // the Hugging Face model metadata and exact file size before saving.
      offlineModelDownloadUrl(selected, selectedFile);
      const response = await apiFetch('/api/cloud-storage/models/download', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_id: selected, file_name: selectedFile }),
      });
      if (!response.ok) throw new Error(await readError(response));
      await refreshQuota();
      setMessage('Model saved in your private cloud library.');
    } catch (cause) {
      setMessage('');
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusyFile('');
    }
  };

  const remove = async (file: StoredModel) => {
    if (!window.confirm('Delete this model file from private cloud storage and free its space?')) return;
    setDeletingId(file.id);
    setError('');
    setMessage('');
    try {
      const response = await apiFetch('/api/cloud-storage/models/' + encodeURIComponent(file.id), {
        method: 'DELETE',
        credentials: 'include',
      });
      if (!response.ok) throw new Error(await readError(response));
      await refreshQuota();
      setMessage('Model file deleted. Its space is now available again.');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setDeletingId('');
    }
  };

  const used = quota?.used_bytes ?? 0;
  const limit = quota?.limit_bytes ?? 5 * GIB;
  const percentage = Math.min(100, limit > 0 ? used / limit * 100 : 0);

  return (
    <section className="mt-4 rounded-xl border p-4 space-y-4"
      style={{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <div className="w-9 h-9 rounded-lg flex items-center justify-center"
            style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-accent)' }}>
            <Cloud size={18} />
          </div>
          <div className="min-w-0">
            <h3 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>Private cloud model library</h3>
            <p className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Your files are private to your signed-in account.</p>
          </div>
        </div>
        <button type="button" onClick={() => void refreshQuota()} disabled={loading}
          className="inline-flex items-center gap-1.5 text-xs px-2.5 py-1.5 rounded-lg border disabled:opacity-50"
          style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-secondary)' }}>
          <RefreshCw size={13} className={loading ? 'animate-spin' : ''} /> Refresh
        </button>
      </div>

      <div className="space-y-2">
        <div className="flex justify-between gap-3 text-xs">
          <span className="flex items-center gap-1.5" style={{ color: 'var(--color-text-secondary)' }}>
            <HardDrive size={13} /> Cloud storage used
          </span>
          <strong style={{ color: 'var(--color-text)' }}>{formatBytes(used)} / {formatBytes(limit)}</strong>
        </div>
        <div className="h-2 rounded-full overflow-hidden" style={{ background: 'var(--color-bg-tertiary)' }}>
          <div className="h-full rounded-full transition-all" style={{ width: percentage + '%', background: 'var(--color-accent)' }} />
        </div>
      </div>

      <div className="flex gap-2">
        <input value={query} onChange={event => setQuery(event.target.value)}
          onKeyDown={event => { if (event.key === 'Enter') void search(); }}
          placeholder="Search public GGUF models on Hugging Face"
          className="min-w-0 flex-1 rounded-lg px-3 py-2 text-sm outline-none"
          style={{ color: 'var(--color-text)', background: 'var(--color-bg)', border: '1px solid var(--color-border)' }} />
        <button type="button" onClick={() => void search()} disabled={searching}
          className="inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm disabled:opacity-50"
          style={{ color: '#fff', background: 'var(--color-accent)' }}>
          <Search size={14} /> Search
        </button>
      </div>

      {models.length > 0 && (
        <div className="space-y-2">
          <label className="block text-xs font-medium" style={{ color: 'var(--color-text-secondary)' }}>Available public GGUF models</label>
          <div className="grid gap-2 sm:grid-cols-2">
            {models.map(model => (
              <button key={model.id} type="button" onClick={() => void chooseModel(model.id)}
                className="text-left rounded-lg border p-3 transition-colors"
                style={{
                  borderColor: selected === model.id ? 'var(--color-accent)' : 'var(--color-border)',
                  background: selected === model.id ? 'var(--color-bg-tertiary)' : 'var(--color-bg)',
                  color: 'var(--color-text)',
                }}>
                <span className="block text-sm font-medium break-all">{model.id}</span>
                <span className="block text-[11px] mt-1" style={{ color: 'var(--color-text-tertiary)' }}>
                  {model.downloads.toLocaleString()} downloads · {model.license || 'license not specified'}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}

      {selected && (
        <div className="space-y-2">
          <label className="block text-xs font-medium" style={{ color: 'var(--color-text-secondary)' }}>
            GGUF file for {selected}
          </label>
          {loadingFiles ? (
            <p className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Loading file list…</p>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <select value={selectedFile} onChange={event => setSelectedFile(event.target.value)}
                className="min-w-0 flex-1 rounded-lg px-3 py-2 text-sm"
                style={{ color: 'var(--color-text)', background: 'var(--color-bg)', border: '1px solid var(--color-border)' }}>
                {files.map(file => (
                  <option key={file.name} value={file.name} disabled={!file.size || file.size > 5 * GIB}>
                    {file.name} — {formatBytes(file.size || 0)}
                  </option>
                ))}
              </select>
              {selectedFileTooLargeForQuota && (
                <p className="w-full text-xs" style={{ color: 'var(--color-error)' }}>
                  This file is larger than the remaining cloud storage space.
                  Delete another stored model or choose a smaller file.
                </p>
              )}
              <button type="button" onClick={() => void download()}
                disabled={
                  !selectedFile
                  || !!busyFile
                  || !quota
                  || storedKeys.has(selected + '|' + selectedFile)
                  || !selectedFileInfo?.size
                  || selectedFileTooLargeForQuota
                }
                className="inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm disabled:opacity-40"
                style={{ background: 'var(--color-accent)', color: '#fff' }}>
                <Download size={14} /> {busyFile ? 'Downloading…' : 'Save to cloud'}
              </button>
            </div>
          )}
        </div>
      )}

      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <h4 className="text-xs font-semibold" style={{ color: 'var(--color-text)' }}>Stored model files</h4>
          <span className="text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>{quota?.files?.length ?? 0} files</span>
        </div>
        {(quota?.files || []).length === 0 ? (
          <p className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>No model files stored yet.</p>
        ) : (
          (quota?.files || []).map(file => (
            <div key={file.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2"
              style={{ background: 'var(--color-bg)', borderColor: 'var(--color-border)' }}>
              <div className="min-w-0">
                <span className="block text-xs font-medium break-all" style={{ color: 'var(--color-text)' }}>{file.model_id}</span>
                <span className="block text-[11px] break-all" style={{ color: 'var(--color-text-tertiary)' }}>
                  {file.file_name} · {formatBytes(file.size_bytes)} · {file.status}
                </span>
              </div>
              <button type="button" onClick={() => void remove(file)} disabled={!!deletingId || file.status !== 'ready'}
                className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs border disabled:opacity-40"
                style={{ color: 'var(--color-error)', borderColor: 'var(--color-border)' }}>
                <Trash2 size={13} /> {deletingId === file.id ? 'Deleting…' : 'Delete'}
              </button>
            </div>
          ))
        )}
      </div>

      {message && <p role="status" className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>{message}</p>}
      {error && <p role="alert" className="text-xs break-words" style={{ color: 'var(--color-error)' }}>{error}</p>}
      <p className="text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
        Files stored here are private cloud copies. They do not install Ollama on this browser or device. Only public, non-gated GGUF files up to 5 GB are supported.
      </p>
    </section>
  );
}
