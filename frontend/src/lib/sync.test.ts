import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
}));
vi.mock('./api', () => ({ apiFetch: mocks.apiFetch }));

import { accountStorageKey, setActiveAccount } from './account-storage';

class MemoryStorage {
  private store = new Map<string, string>();

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.store.set(key, String(value));
  }

  removeItem(key: string): void {
    this.store.delete(key);
  }
}

const response = (body: unknown) =>
  new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });

beforeEach(() => {
  vi.resetModules();
  vi.clearAllMocks();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage =
    new MemoryStorage();
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage =
    undefined;
});

describe('cross-device model preference sync', () => {
  it('keeps and uploads the local model when the server has no saved choice', async () => {
    setActiveAccount('google-user');
    const settingsKey = accountStorageKey('openjarvis-settings');
    localStorage.setItem(
      settingsKey,
      JSON.stringify({ defaultModel: 'qwen3:8b' }),
    );
    const { useAppStore } = await import('./store');
    useAppStore.getState().setModels([
      { id: 'gemini-3.5-flash-lite', object: 'model', created: 0, owned_by: 'openjarvis' },
      { id: 'qwen3:8b', object: 'model', created: 0, owned_by: 'openjarvis' },
    ]);

    const syncedState = {
      state: {
        version: 1,
        settings: { defaultModel: '' },
        conversations: {},
        activeId: null,
      },
      revision: 1,
      updatedAt: '2026-12-22T16:00:00.000Z',
    };
    mocks.apiFetch.mockImplementation(async (_path: string, init?: RequestInit) => {
      if (_path === '/api/auth/session') {
        return response({ enabled: true, authenticated: true });
      }
      if (init?.method === 'PUT') {
        return response({ revision: 2, updatedAt: '2026-12-22T16:01:00.000Z' });
      }
      return response(syncedState);
    });

    const { startCrossDeviceSync } = await import('./sync');
    const stopSync = await startCrossDeviceSync();
    stopSync();

    expect(useAppStore.getState().selectedModel).toBe('qwen3:8b');
    expect(
      JSON.parse(localStorage.getItem(settingsKey) || '{}').defaultModel,
    ).toBe('qwen3:8b');
    const push = mocks.apiFetch.mock.calls.find(
      ([path, init]) => path === '/api/sync/state' && init?.method === 'PUT',
    );
    expect(push).toBeDefined();
    expect(
      JSON.parse(push?.[1]?.body as string).settings.defaultModel,
    ).toBe('qwen3:8b');
  });
});
