import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelInfo } from '../types';
import { accountStorageKey, setActiveAccount } from './account-storage';

class MemoryStorage {
  private store = new Map<string, string>();

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.store.set(key, String(value));
  }
}

const model = (id: string, owned_by = 'openjarvis'): ModelInfo => ({
  id,
  object: 'model',
  created: 0,
  owned_by,
});

beforeEach(() => {
  vi.resetModules();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage =
    new MemoryStorage();
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage =
    undefined;
});

describe('setModels', () => {
  it('does not select an embedding-only model', async () => {
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([model('nomic-embed-text')]);

    expect(useAppStore.getState().selectedModel).toBe('');
  });

  it('prefers Gemini Flash when it is available', async () => {
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([
      model('nvidia/nemotron'),
      model('gemini-3.5-flash-lite'),
    ]);

    expect(useAppStore.getState().selectedModel).toBe('gemini-3.5-flash-lite');
    expect(useAppStore.getState().settings.defaultModel).toBe('gemini-3.5-flash-lite');
    expect(
      JSON.parse(localStorage.getItem('openjarvis-settings') || '{}').defaultModel,
    ).toBe('gemini-3.5-flash-lite');
  });

  it('prefers Gemini Flash over a stale saved model preference', async () => {
    localStorage.setItem(
      'openjarvis-settings',
      JSON.stringify({ defaultModel: 'nvidia/nemotron' }),
    );
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([
      model('nvidia/nemotron'),
      model('gemini-3.5-flash-lite'),
    ]);

    expect(useAppStore.getState().selectedModel).toBe('gemini-3.5-flash-lite');
  });

  it('restores the selected model saved in the active account settings', async () => {
    setActiveAccount('account-one');
    const { useAppStore } = await import('./store');

    useAppStore.getState().setSelectedModel('qwen3:8b');

    const settingsKey = accountStorageKey('openjarvis-settings');
    expect(
      JSON.parse(localStorage.getItem(settingsKey) || '{}').defaultModel,
    ).toBe('qwen3:8b');

    vi.resetModules();
    const { useAppStore: reloadedStore } = await import('./store');
    reloadedStore.getState().setModels([
      model('gemini-3.5-flash-lite'),
      model('qwen3:8b'),
    ]);

    expect(reloadedStore.getState().selectedModel).toBe('qwen3:8b');
  });

  it('saves model changes to the account active when the model is selected', async () => {
    const { useAppStore } = await import('./store');

    setActiveAccount('account-after-store-load');
    useAppStore.getState().setSelectedModel('qwen3:8b');

    const accountSettingsKey = accountStorageKey('openjarvis-settings');
    expect(
      JSON.parse(localStorage.getItem(accountSettingsKey) || '{}').defaultModel,
    ).toBe('qwen3:8b');
  });

  it('keeps Gemini 3.5 Flash-Lite selected after reload and model discovery', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('gemini-3.5-flash-lite');

    vi.resetModules();
    const { useAppStore: reloadedStore } = await import('./store');
    reloadedStore.getState().setModels([
      model('qwen3:8b'),
      model('gemini-3.5-flash-lite'),
    ]);

    expect(reloadedStore.getState().selectedModel).toBe('gemini-3.5-flash-lite');
  });

  it('replaces an already selected NVIDIA model with Gemini Flash', async () => {
    const { useAppStore } = await import('./store');

    useAppStore.getState().setSelectedModel('nvidia/nemotron');
    useAppStore.getState().setModels([
      model('nvidia/nemotron', 'nim'),
      model('gemini-3.5-flash-lite'),
    ]);

    expect(useAppStore.getState().selectedModel).toBe('gemini-3.5-flash-lite');
  });

  it('does not expose NVIDIA NIM models as selectable chat models', async () => {
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([
      model('meta/llama-3.1-70b', 'nim'),
      model('gemini-3.5-flash-lite'),
    ]);

    expect(useAppStore.getState().models.map((m) => m.id)).toEqual([
      'gemini-3.5-flash-lite',
    ]);
    expect(useAppStore.getState().selectedModel).toBe('gemini-3.5-flash-lite');
  });

  it('clears a missing selection when no chat fallback exists', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('deleted-chat-model');

    useAppStore.getState().setModels([model('nomic-embed-text')]);

    expect(useAppStore.getState().selectedModel).toBe('');
  });

  it('replaces an embedding selection with an available chat model', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('all-minilm:latest');

    useAppStore.getState().setModels([
      model('all-minilm:latest'),
      model('qwen3.5:4b'),
    ]);

    expect(useAppStore.getState().selectedModel).toBe('qwen3.5:4b');
  });
});
