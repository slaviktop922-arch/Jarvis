import { describe, expect, it, vi } from 'vitest';
import {
  fetchOfflineModelFiles,
  offlineModelDownloadUrl,
  searchOfflineModels,
} from './offline-model-catalog';

describe('offline model catalogue', () => {
  it('searches the Hub for GGUF repositories and ignores non-GGUF results', async () => {
    const fetcher = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [
        { id: 'Qwen/Qwen3-GGUF', library_name: 'gguf', downloads: 12, tags: ['license:apache-2.0', 'text-generation'] },
        { id: 'someone/not-gguf', library_name: 'transformers', tags: ['text-generation'] },
      ],
    });
    const results = await searchOfflineModels('qwen', 20, fetcher);
    expect(results).toHaveLength(1);
    expect(results[0].id).toBe('Qwen/Qwen3-GGUF');
    expect(results[0].license).toBe('apache-2.0');
    expect(String(fetcher.mock.calls[0][0])).toContain('filter=gguf');
    expect(String(fetcher.mock.calls[0][0])).toContain('search=qwen');
  });

  it('returns exact GGUF sizes and ignores unsafe or unrelated files', async () => {
    const fetcher = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        siblings: [
          { rfilename: 'Q4_K_M/model.gguf', lfs: { size: 1234, oid: 'a'.repeat(64) } },
          { rfilename: 'README.md', size: 10 },
          { rfilename: '../escape.gguf', size: 20 },
        ],
      }),
    });
    await expect(fetchOfflineModelFiles('Qwen/Qwen3-GGUF', fetcher)).resolves.toEqual([
      { name: 'Q4_K_M/model.gguf', size: 1234, sha256: 'a'.repeat(64) },
    ]);
  });

  it('builds only safe HTTPS model download URLs', () => {
    expect(offlineModelDownloadUrl('Qwen/Qwen3-GGUF', 'Q4_K_M/model.gguf'))
      .toBe('https://huggingface.co/Qwen/Qwen3-GGUF/resolve/main/Q4_K_M/model.gguf');
    expect(() => offlineModelDownloadUrl('bad id/repo', 'model.gguf')).toThrow();
    expect(() => offlineModelDownloadUrl('owner/repo', '../model.gguf')).toThrow();
  });
});
