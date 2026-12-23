import { create } from 'zustand';
import { synthesizeSpeech, fetchTtsHealth } from './api';
import { toSpeakableText } from './message-text';

export type TtsState = 'idle' | 'loading' | 'speaking';

/**
 * Voice output is a single shared resource: one utterance at a time, for the
 * whole app. The state lives in one store rather than per component, because a
 * per-component hook would give every message its own audio element -- two
 * replies would then talk over each other, and autoplay would make that the
 * normal case rather than the exception.
 */
interface TtsStore {
  state: TtsState;
  /** id of the message currently loading or speaking, if any. */
  speakingId: string | null;
  error: string | null;
  /** Message whose read-aloud attempt failed, if any. */
  errorId: string | null;
  /** null until the health probe has answered. */
  available: boolean | null;
  /** Prevents normal reply autoplay from duplicating voice-chat playback. */
  voiceChatActive: boolean;
  /** Last message spoken by autoplay, so a re-render never repeats it. */
  autoSpokenId: string | null;
  speak: (id: string, text: string) => Promise<void>;
  stop: () => void;
  ensureHealth: () => Promise<void>;
  setVoiceChatActive: (active: boolean) => void;
  markAutoSpoken: (id: string) => void;
}

// Playback handles are not render state -- keeping them out of the store avoids
// re-rendering every subscriber when an audio element is swapped.
let audio: HTMLAudioElement | null = null;
let objectUrl: string | null = null;
let controller: AbortController | null = null;
let token = 0;
let healthProbe: Promise<void> | null = null;
let cancelBrowserSpeechStream: (() => void) | null = null;

function hasBrowserTts(): boolean {
  return typeof window !== 'undefined'
    && 'speechSynthesis' in window
    && 'SpeechSynthesisUtterance' in window;
}

function chooseMaleBrowserVoice(): SpeechSynthesisVoice | null {
  if (!hasBrowserTts()) return null;
  const voices = typeof window.speechSynthesis.getVoices === 'function'
    ? window.speechSynthesis.getVoices()
    : [];
  if (!voices.length) return null;

  const language = (navigator.language || 'en-US').toLowerCase();
  const maleNames = /\b(male|man|david|daniel|alex|george|thomas|mark|richard|michael|john|ravi|fred|guy|harold|aaron|christopher|jorge|diego|carlos|juan|mikhail|dmitry|ivan)\b/i;
  const femaleNames = /\b(female|woman|samantha|victoria|karen|susan|zira|anna|emma|sophie|alice|olivia|amy|jenny|helen|maria|tessa|serena|natalie|kate|katy)\b/i;

  const ranked = voices
    .map((voice) => {
      const name = `${voice.name} ${voice.voiceURI}`.toLowerCase();
      let score = 0;
      if (maleNames.test(name)) score += 100;
      if (femaleNames.test(name)) score -= 100;
      if (voice.localService) score += 10;
      if (voice.lang?.toLowerCase().startsWith(language.split('-')[0])) score += 20;
      return { voice, score };
    })
    .sort((a, b) => b.score - a.score);

  return ranked[0].score > 0 ? ranked[0].voice : null;
}

function configureBrowserUtterance(utterance: SpeechSynthesisUtterance): void {
  const maleVoice = chooseMaleBrowserVoice();
  if (maleVoice) {
    utterance.voice = maleVoice;
  }
  utterance.pitch = 0.92;
}

/** Only a stream ending in the active conversation may trigger autoplay. */
export function shouldAutoplayFinishedReply(
  previousStreamingConversationId: string | null,
  activeId: string | null,
  streamIsActive: boolean,
  lastMessage: { id: string; role: string } | undefined,
  autoSpokenId: string | null,
): boolean {
  return previousStreamingConversationId !== null
    && previousStreamingConversationId === activeId
    && !streamIsActive
    && lastMessage !== undefined
    && lastMessage.role === 'assistant'
    && lastMessage.id !== autoSpokenId;
}

export interface BrowserSpeechStream {
  readonly completion: Promise<void>;
  readonly hasQueuedText: boolean;
  enqueue: (text: string) => void;
  finish: () => Promise<void>;
}

/**
 * Queue sentence-sized browser utterances while a voice-chat reply is
 * streaming, so playback can begin before the model finishes its response.
 */
export function beginBrowserSpeechStream(
  id: string,
  onSpeaking: () => void,
): BrowserSpeechStream | null {
  if (!hasBrowserTts()) return null;

  token += 1;
  const mine = token;
  teardown();
  useTtsStore.setState({
    state: 'loading',
    speakingId: id,
    error: null,
    errorId: null,
  });

  let pending = 0;
  let finished = false;
  let hasQueuedText = false;
  let resolveCompletion!: () => void;
  const completion = new Promise<void>((resolve) => {
    resolveCompletion = resolve;
  });

  const completeIfReady = () => {
    if (!finished || pending > 0) return;
    if (cancelBrowserSpeechStream === cancel) cancelBrowserSpeechStream = null;
    if (mine === token) useTtsStore.setState({ state: 'idle', speakingId: null });
    resolveCompletion();
  };
  const cancel = () => {
    finished = true;
    pending = 0;
    resolveCompletion();
  };
  cancelBrowserSpeechStream = cancel;

  return {
    completion,
    get hasQueuedText() {
      return hasQueuedText;
    },
    enqueue: (text) => {
      const speakable = toSpeakableText(text);
      if (!speakable || mine !== token || finished) return;

      const utterance = new SpeechSynthesisUtterance(speakable);
      let settled = false;
      utterance.lang = navigator.language || 'en-US';
      utterance.rate = 1.08;
      configureBrowserUtterance(utterance);
      utterance.onstart = () => {
        if (mine !== token) return;
        onSpeaking();
        useTtsStore.setState({ state: 'speaking', speakingId: id });
      };
      utterance.onend = () => {
        if (mine !== token || settled) return;
        settled = true;
        pending -= 1;
        completeIfReady();
      };
      utterance.onerror = () => {
        if (mine !== token || settled) return;
        settled = true;
        pending -= 1;
        useTtsStore.setState({
          error: 'Browser speech playback failed',
          errorId: id,
        });
        completeIfReady();
      };

      pending += 1;
      try {
        window.speechSynthesis.speak(utterance);
        hasQueuedText = true;
      } catch {
        settled = true;
        pending -= 1;
        useTtsStore.setState({
          error: 'Browser speech playback failed',
          errorId: id,
        });
        completeIfReady();
      }
    },
    finish: () => {
      finished = true;
      completeIfReady();
      return completion;
    },
  };
}

function teardown(): void {
  const cancelStream = cancelBrowserSpeechStream;
  cancelBrowserSpeechStream = null;
  cancelStream?.();
  if (audio) {
    // Detach first: clearing src re-runs the media load algorithm, which fails
    // on an empty source and dispatches an `error` event. With the handler
    // still attached that surfaces as a bogus "Playback failed" after every
    // successful utterance.
    audio.onended = null;
    audio.onerror = null;
    audio.pause();
    audio.src = '';
    audio = null;
  }
  if (objectUrl) {
    URL.revokeObjectURL(objectUrl);
    objectUrl = null;
  }
  if (controller) {
    controller.abort();
    controller = null;
  }
  if (hasBrowserTts()) window.speechSynthesis.cancel();
}

function speakInBrowser(
  id: string,
  text: string,
  mine: number,
  set: (partial: Partial<TtsStore>) => void,
  onError?: () => void,
): boolean {
  if (!hasBrowserTts() || mine !== token) return false;

  teardown();
  try {
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = navigator.language || 'en-US';
    utterance.rate = 1.08;
    configureBrowserUtterance(utterance);
    utterance.onend = () => {
      if (mine === token) set({ state: 'idle', speakingId: null });
    };
    utterance.onerror = () => {
      if (mine !== token) return;
      if (onError) {
        onError();
      } else {
        set({ state: 'idle', speakingId: null, error: 'Browser speech playback failed', errorId: id });
      }
    };
    window.speechSynthesis.speak(utterance);
    set({ state: 'speaking', speakingId: id });
    return true;
  } catch {
    return false;
  }
}

export const useTtsStore = create<TtsStore>((set, get) => ({
  state: 'idle',
  speakingId: null,
  error: null,
  errorId: null,
  available: null,
  voiceChatActive: false,
  autoSpokenId: null,

  ensureHealth: () => {
    if (healthProbe) return healthProbe;
    healthProbe = fetchTtsHealth()
      .then((health) => {
        const available = health.available || hasBrowserTts();
        set({ available });
        if (!available) healthProbe = null;
      })
      .catch(() => {
        const available = hasBrowserTts();
        set({ available });
        if (!available) healthProbe = null;
      });
    return healthProbe;
  },

  setVoiceChatActive: (active) => set({ voiceChatActive: active }),

  markAutoSpoken: (id: string) => set({ autoSpokenId: id }),

  speak: async (id: string, text: string) => {
    const trimmed = toSpeakableText(text);
    if (!trimmed) return;

    // Bump before teardown so a synthesis still in flight is both aborted and
    // fenced off by the token, even if the abort loses the race.
    token += 1;
    const mine = token;
    teardown();
    set({ state: 'loading', speakingId: id, error: null, errorId: null });

    // Prefer the device's speech engine: it can start immediately without
    // waiting for a network round-trip to the TTS service. The server remains
    // the fallback when browser synthesis is unavailable or errors.
    if (speakInBrowser(id, trimmed, mine, set, () => {
      if (mine === token) void speakOnServer(id, trimmed, mine, set);
    })) return;

    await speakOnServer(id, trimmed, mine, set);
  },

  stop: () => {
    token += 1;
    teardown();
    set({ state: 'idle', speakingId: null, error: null, errorId: null });
  },
}));

async function speakOnServer(
  id: string,
  trimmed: string,
  mine: number,
  set: (partial: Partial<TtsStore>) => void,
): Promise<void> {
  if (mine !== token) return;
  const ac = new AbortController();
  controller = ac;
  set({ state: 'loading', speakingId: id });

  try {
    const blob = await synthesizeSpeech(trimmed, { signal: ac.signal });
    if (mine !== token) return;

    const url = URL.createObjectURL(blob);
    objectUrl = url;
    const el = new Audio(url);
    audio = el;

    el.onended = () => {
      if (mine !== token) return;
      teardown();
      set({ state: 'idle', speakingId: null });
    };
    el.onerror = () => {
      if (mine !== token) return;
      if (speakInBrowser(id, trimmed, mine, set)) return;
      teardown();
      set({ state: 'idle', speakingId: null, error: 'Playback failed', errorId: id });
    };

    await el.play();
    if (mine === token) set({ state: 'speaking', speakingId: id });
  } catch (err) {
    if (mine !== token) return;
    if (err instanceof DOMException && err.name === 'AbortError') return;
    // If browser speech was attempted first, this is the server fallback and
    // must not recurse back into browser synthesis.
    teardown();
    set({
      state: 'idle',
      speakingId: null,
      error: err instanceof Error ? err.message : 'Speech synthesis failed',
      errorId: id,
    });
  }
}

/** Test seam: reset module-level playback handles between cases. */
export function __resetTtsForTests(): void {
  teardown();
  token = 0;
  healthProbe = null;
  useTtsStore.setState({
    state: 'idle',
    speakingId: null,
    error: null,
    errorId: null,
    available: null,
    voiceChatActive: false,
    autoSpokenId: null,
  });
}
