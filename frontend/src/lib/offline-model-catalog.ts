export interface OfflineModelSummary {
  id: string;
  author: string;
  downloads: number;
  likes: number;
  lastModified: string | null;
  gated: boolean;
  license: string | null;
  tags: string[];
}

export interface OfflineModelFile {
  name: string;
  size: number | null;
  sha256: string | null;
}

const HF_API = 'https://huggingface.co/api';
const MODEL_ID = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function normalizeModel(value: unknown): OfflineModelSummary | null {
  if (!isRecord(value) || typeof value.id !== 'string' || !MODEL_ID.test(value.id)) {
    return null;
  }
  const tags = Array.isArray(value.tags)
    ? value.tags.filter((tag): tag is string => typeof tag === 'string')
    : [];
  const library = typeof value.library_name === 'string' ? value.library_name : '';
  if (library !== 'gguf' && !tags.some((tag) => tag.toLowerCase() === 'gguf')) {
    return null;
  }
  const licenseTag = tags.find((tag) => tag.startsWith('license:'));
  return {
    id: value.id,
    author: value.id.split('/')[0],
    downloads: typeof value.downloads === 'number' ? value.downloads : 0,
    likes: typeof value.likes === 'number' ? value.likes : 0,
    lastModified: typeof value.lastModified === 'string' ? value.lastModified : null,
    gated: value.gated === true || (typeof value.gated === 'string' && value.gated !== 'false'),
    license: licenseTag ? licenseTag.slice('license:'.length) : null,
    tags,
  };
}

/** Search the public Hugging Face Hub for GGUF repositories. No chat data is sent. */
export async function searchOfflineModels(
  query: string,
  limit = 30,
  fetcher: typeof fetch = fetch,
): Promise<OfflineModelSummary[]> {
  const safeLimit = Math.max(1, Math.min(100, Math.floor(limit) || 30));
  const params = new URLSearchParams({
    filter: 'gguf',
    sort: 'downloads',
    direction: '-1',
    limit: String(safeLimit),
  });
  if (query.trim()) params.set('search', query.trim().slice(0, 120));
  const response = await fetcher(`${HF_API}/models?${params.toString()}`, {
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) throw new Error(`Hugging Face search failed: ${response.status}`);
  const payload: unknown = await response.json();
  if (!Array.isArray(payload)) throw new Error('Hugging Face returned an invalid model catalogue');
  return payload.map(normalizeModel).filter((model): model is OfflineModelSummary => model !== null);
}

/** Read exact GGUF file sizes from Hub metadata before offering a download. */
export async function fetchOfflineModelFiles(
  modelId: string,
  fetcher: typeof fetch = fetch,
): Promise<OfflineModelFile[]> {
  if (!MODEL_ID.test(modelId)) throw new Error('Invalid Hugging Face model ID');
  const safeId = modelId.split('/').map(encodeURIComponent).join('/');
  const response = await fetcher(`${HF_API}/models/${safeId}?blobs=true`, {
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) throw new Error(`Could not read model files: ${response.status}`);
  const payload: unknown = await response.json();
  if (!isRecord(payload) || !Array.isArray(payload.siblings)) {
    throw new Error('Hugging Face returned invalid model file metadata');
  }
  return payload.siblings.flatMap((entry): OfflineModelFile[] => {
    if (!isRecord(entry) || typeof entry.rfilename !== 'string') return [];
    const name = entry.rfilename;
    if (!name.toLowerCase().endsWith('.gguf') || name.startsWith('/') || name.split('/').includes('..')) return [];
    const lfs = isRecord(entry.lfs) ? entry.lfs : null;
    const size = typeof lfs?.size === 'number'
      ? lfs.size
      : typeof entry.size === 'number' ? entry.size : null;
    const sha256 = typeof lfs?.oid === 'string' && /^[a-f0-9]{64}$/i.test(lfs.oid)
      ? lfs.oid : null;
    return [{ name, size, sha256 }];
  });
}

/** Build a download URL only for a validated model ID and relative GGUF path. */
export function offlineModelDownloadUrl(modelId: string, fileName: string): string {
  if (!MODEL_ID.test(modelId)) throw new Error('Invalid Hugging Face model ID');
  if (!fileName || fileName.startsWith('/') || fileName.split('/').includes('..') || !fileName.toLowerCase().endsWith('.gguf')) {
    throw new Error('Invalid GGUF file path');
  }
  const safeId = modelId.split('/').map(encodeURIComponent).join('/');
  const safeFile = fileName.split('/').map(encodeURIComponent).join('/');
  return `https://huggingface.co/${safeId}/resolve/main/${safeFile}`;
}
