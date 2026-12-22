import { accountStorageKey } from './account-storage';
import { apiFetch } from './api';
import { useAppStore } from './store';
import type { Settings } from './store';
import type { ChatMessage, Conversation } from '../types';

const SYNC_META_KEY = 'openjarvis-sync-meta';

interface SyncMeta {
  updatedAt: string | null;
  revision: number;
  localUpdatedAt: number;
}

interface SyncEnvelope {
  state: {
    version: number;
    settings: Record<string, unknown>;
    conversations: Record<string, unknown>;
    activeId: string | null;
  };
  revision: number;
  updatedAt: string;
}

function readMeta(): SyncMeta {
  try {
    const raw = localStorage.getItem(accountStorageKey(SYNC_META_KEY));
    return raw ? JSON.parse(raw) as SyncMeta : {
      updatedAt: null,
      revision: 0,
      localUpdatedAt: 0,
    };
  } catch {
    return { updatedAt: null, revision: 0, localUpdatedAt: 0 };
  }
}

function writeMeta(meta: SyncMeta): void {
  localStorage.setItem(accountStorageKey(SYNC_META_KEY), JSON.stringify(meta));
}

function localState() {
  const state = useAppStore.getState();
  const settings = { ...state.settings } as Record<string, unknown>;
  delete settings.apiUrl;
  delete settings.apiKey;

  const conversations = Object.fromEntries(
    state.conversations.map((conversation) => [conversation.id, {
      ...conversation,
      messages: state.activeId === conversation.id ? state.messages : conversation.messages,
    }]),
  );

  return {
    version: 1,
    settings,
    conversations,
    activeId: state.activeId,
  };
}

async function applyServerState(envelope: SyncEnvelope): Promise<boolean> {
  const state = envelope.state;
  const settingsKey = accountStorageKey('openjarvis-settings');
  const conversationsKey = accountStorageKey('openjarvis-conversations');
  const currentSettings = useAppStore.getState().settings;

  const localSettings = (() => {
    try {
      return JSON.parse(localStorage.getItem(settingsKey) || '{}') as Record<string, unknown>;
    } catch {
      return {};
    }
  })();
  const syncedDefaultModel = typeof state.settings?.defaultModel === 'string'
    ? state.settings.defaultModel.trim()
    : '';
  const localDefaultModel =
    (typeof localSettings.defaultModel === 'string' && localSettings.defaultModel.trim())
    || currentSettings.defaultModel
    || useAppStore.getState().selectedModel;
  const preserveLocalModel = !syncedDefaultModel && Boolean(localDefaultModel);

  const mergedSettings: Settings = {
    ...currentSettings,
    ...(state.settings || {}),
    defaultModel: syncedDefaultModel || localDefaultModel,
    apiUrl: (typeof localSettings.apiUrl === 'string' ? localSettings.apiUrl : useAppStore.getState().settings.apiUrl),
    apiKey: (typeof localSettings.apiKey === 'string' ? localSettings.apiKey : useAppStore.getState().settings.apiKey),
  } as Settings;
  localStorage.setItem(settingsKey, JSON.stringify(mergedSettings));

  const conversationStore = {
    version: 1,
    conversations: state.conversations || {},
    activeId: state.activeId ?? null,
  };
  localStorage.setItem(conversationsKey, JSON.stringify(conversationStore));

  const conversations = Object.values(conversationStore.conversations) as Conversation[];
  conversations.sort((a, b) => {
    const left = (conversationStore.conversations as Record<string, { updatedAt?: number }>)[a.id]?.updatedAt ?? 0;
    const right = (conversationStore.conversations as Record<string, { updatedAt?: number }>)[b.id]?.updatedAt ?? 0;
    return right - left;
  });
  const activeConversation = conversationStore.activeId
    ? conversationStore.conversations[conversationStore.activeId as keyof typeof conversationStore.conversations]
    : null;

  useAppStore.setState({
    settings: mergedSettings as Settings,
    selectedModel:
      (typeof mergedSettings.defaultModel === 'string' && mergedSettings.defaultModel)
        || useAppStore.getState().selectedModel,
    conversations,
    activeId: conversationStore.activeId,
    messages: (activeConversation as Conversation | null)?.messages as ChatMessage[] ?? [],
  });

  writeMeta({
    updatedAt: envelope.updatedAt,
    revision: envelope.revision,
    localUpdatedAt: Date.now(),
  });
  return preserveLocalModel;
}

export async function startCrossDeviceSync(): Promise<() => void> {
  const sessionResponse = await apiFetch('/api/auth/session', {
    credentials: 'same-origin',
    cache: 'no-store',
  });
  if (!sessionResponse.ok) return () => {};
  const session = await sessionResponse.json() as { enabled?: boolean; authenticated?: boolean };
  if (!session.enabled || !session.authenticated) return () => {};

  let stopped = false;
  let pushTimer: ReturnType<typeof setTimeout> | null = null;

  const pull = async (): Promise<boolean> => {
    if (stopped) return false;
    const response = await apiFetch('/api/sync/state', {
      credentials: 'same-origin',
      cache: 'no-store',
    });
    if (!response.ok) return false;
    const envelope = await response.json() as SyncEnvelope | null;
    if (!envelope) return false;
    const meta = readMeta();
    if (!meta.updatedAt || envelope.updatedAt > meta.updatedAt) {
      return applyServerState(envelope);
    }
    return false;
  };

  const push = async () => {
    if (stopped) return;
    const meta = readMeta();
    const response = await apiFetch('/api/sync/state', {
      method: 'PUT',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...localState(),
        updatedAt: new Date().toISOString(),
      }),
    });
    if (!response.ok) return;
    const envelope = await response.json() as SyncEnvelope;
    writeMeta({
      updatedAt: envelope.updatedAt,
      revision: envelope.revision,
      localUpdatedAt: meta.localUpdatedAt,
    });
  };

  const localModelPreserved = await pull();
  const serverEnvelope = await apiFetch('/api/sync/state', {
    credentials: 'same-origin',
    cache: 'no-store',
  }).then((response) => response.ok ? response.json() as Promise<SyncEnvelope | null> : null).catch(() => null);
  if (!serverEnvelope || localModelPreserved) await push();

  const unsubscribe = useAppStore.subscribe(() => {
    const meta = readMeta();
    writeMeta({ ...meta, localUpdatedAt: Date.now() });
    if (pushTimer) clearTimeout(pushTimer);
    pushTimer = setTimeout(() => { void push(); }, 700);
  });
  const pollTimer = setInterval(() => { void pull(); }, 15000);

  return () => {
    stopped = true;
    unsubscribe();
    clearInterval(pollTimer);
    if (pushTimer) clearTimeout(pushTimer);
  };
}
