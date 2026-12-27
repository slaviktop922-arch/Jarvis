import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./api', () => ({
  synthesizeSpeech: vi.fn(),
  fetchTtsHealth: vi.fn(),
}));

import { synthesizeSpeech, fetchTtsHealth } from './api';
import {
  beginBrowserSpeechStream,
  useTtsStore,
  __resetTtsForTests,
  shouldAutoplayFinishedReply,
} from './tts';

const synth = vi.mocked(synthesizeSpeech);
const health = vi.mocked(fetchTtsHealth);

/** Minimal HTMLAudioElement stand-in; jsdom cannot decode or play real audio. */
class FakeAudio {
  static instances: FakeAudio[] = [];
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  src: string;
  paused = false;
  playCalls = 0;

  constructor(src: string) {
    this.src = src;
    FakeAudio.instances.push(this);
  }

  play(): Promise<void> {
    this.playCalls += 1;
    return Promise.resolve();
  }

  pause(): void {
    this.paused = true;
  }
}

const created: string[] = [];
const revoked: string[] = [];
let urlCounter = 0;

beforeEach(() => {
  vi.stubGlobal('Audio', FakeAudio as unknown as typeof Audio);
  vi.stubGlobal('URL', {
    createObjectURL: () => {
      const url = `blob:fake/${++urlCounter}`;
      created.push(url);
      return url;
    },
    revokeObjectURL: (url: string) => {
      revoked.push(url);
    },
  });

  synth.mockReset();
  health.mockReset();

  // Reset the store first: it tears down whatever the previous test left
  // playing, and that teardown revokes a URL. Clearing the ledgers afterwards
  // keeps that bookkeeping out of this test's assertions.
  __resetTtsForTests();
  FakeAudio.instances = [];
  created.length = 0;
  revoked.length = 0;
  urlCounter = 0;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('shared voice output', () => {
  it('plays one utterance and reports which message owns it', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Hallo');

    expect(FakeAudio.instances).toHaveLength(1);
    expect(FakeAudio.instances[0].playCalls).toBe(1);
    expect(useTtsStore.getState().state).toBe('speaking');
    expect(useTtsStore.getState().speakingId).toBe('m1');
  });

  it('starting a second message stops the first instead of overlapping it', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Erste');
    const first = FakeAudio.instances[0];

    await useTtsStore.getState().speak('m2', 'Zweite');

    expect(first.paused).toBe(true);
    expect(useTtsStore.getState().speakingId).toBe('m2');
    expect(revoked).toContain(created[0]);
  });

  it('aborts a synthesis that is superseded before it resolves', async () => {
    const pending = deferred<Blob>();
    synth.mockReturnValueOnce(pending.promise);
    synth.mockResolvedValueOnce(new Blob(['wav']));

    const firstCall = useTtsStore.getState().speak('m1', 'Erste');
    const signal = synth.mock.calls[0][1]?.signal as AbortSignal;
    expect(signal.aborted).toBe(false);

    await useTtsStore.getState().speak('m2', 'Zweite');
    expect(signal.aborted).toBe(true);

    // The stale response must not start playback or leak its blob URL.
    pending.resolve(new Blob(['stale']));
    await firstCall;

    expect(FakeAudio.instances).toHaveLength(1);
    expect(useTtsStore.getState().speakingId).toBe('m2');
  });

  it('stop() halts playback and revokes the blob URL', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Hallo');
    useTtsStore.getState().stop();

    expect(FakeAudio.instances[0].paused).toBe(true);
    expect(revoked).toEqual(created);
    expect(useTtsStore.getState().state).toBe('idle');
    expect(useTtsStore.getState().speakingId).toBeNull();
  });

  it('finishing playback leaves no error behind', async () => {
    synth.mockResolvedValue(new Blob(['wav']));

    await useTtsStore.getState().speak('m1', 'Hallo');
    const el = FakeAudio.instances[0];

    el.onended?.();
    // Clearing src fires a media error; the handler must already be detached.
    el.onerror?.();

    expect(useTtsStore.getState().error).toBeNull();
    expect(useTtsStore.getState().state).toBe('idle');
    expect(revoked).toEqual(created);
  });

  it('surfaces a synthesis failure', async () => {
    synth.mockRejectedValue(new Error('No text-to-speech backend available'));

    await useTtsStore.getState().speak('m1', 'Hallo');

    expect(useTtsStore.getState().error).toBe('No text-to-speech backend available');
    expect(useTtsStore.getState().errorId).toBe('m1');
    expect(useTtsStore.getState().state).toBe('idle');
  });

  it('falls back to browser speech when server synthesis fails', async () => {
    const spoken: Array<{ text: string; lang: string; voice: string | null; pitch: number }> = [];
    class FakeUtterance {
      lang = '';
      voice: SpeechSynthesisVoice | null = null;
      pitch = 1;
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;

      constructor(readonly text: string) {}
    }
    const speechSynthesis = {
      cancel: vi.fn(),
      getVoices: vi.fn(() => [
        { name: 'Samantha', voiceURI: 'Samantha', lang: 'ru-RU', localService: true },
        { name: 'Dmitry', voiceURI: 'Dmitry', lang: 'ru-RU', localService: true },
      ]),
      speak: vi.fn((utterance: FakeUtterance) => {
        spoken.push({
          text: utterance.text,
          lang: utterance.lang,
          voice: utterance.voice?.name ?? null,
          pitch: utterance.pitch,
        });
      }),
    };
    vi.stubGlobal('window', {
      location: { hostname: 'jarvis.example' },
      speechSynthesis,
      SpeechSynthesisUtterance: FakeUtterance,
    });
    vi.stubGlobal('navigator', { language: 'ru-RU' });
    vi.stubGlobal('SpeechSynthesisUtterance', FakeUtterance);
    synth.mockRejectedValue(new Error('TTS backend failed'));

    await useTtsStore.getState().speak('m1', 'Привет, Джарвис');

    expect(spoken).toEqual([{
      text: 'Привет, Джарвис',
      lang: 'ru-RU',
      voice: 'Dmitry',
      pitch: 0.92,
    }]);
    expect(useTtsStore.getState().state).toBe('speaking');
  });

  it('starts browser speech as sentence chunks arrive and finishes after playback', async () => {
    class FakeUtterance {
      lang = '';
      rate = 1;
      onstart: (() => void) | null = null;
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;

      constructor(readonly text: string) {}
    }
    const utterances: FakeUtterance[] = [];
    const speechSynthesis = {
      cancel: vi.fn(),
      speak: vi.fn((utterance: FakeUtterance) => utterances.push(utterance)),
    };
    vi.stubGlobal('window', {
      location: { hostname: 'jarvis.example' },
      speechSynthesis,
      SpeechSynthesisUtterance: FakeUtterance,
    });
    vi.stubGlobal('navigator', { language: 'ru-RU' });
    vi.stubGlobal('SpeechSynthesisUtterance', FakeUtterance);

    const onSpeaking = vi.fn();
    const stream = beginBrowserSpeechStream('m1', onSpeaking);
    expect(stream).not.toBeNull();
    stream!.enqueue('Первое предложение.');

    expect(speechSynthesis.speak).toHaveBeenCalledOnce();
    expect(utterances[0].text).toBe('Первое предложение.');
    expect(utterances[0].lang).toBe('ru-RU');
    expect(utterances[0].rate).toBe(1.08);

    utterances[0].onstart?.();
    expect(onSpeaking).toHaveBeenCalledOnce();
    expect(useTtsStore.getState().state).toBe('speaking');

    let completed = false;
    const completion = stream!.finish().then(() => { completed = true; });
    expect(completed).toBe(false);
    utterances[0].onend?.();
    await completion;

    expect(completed).toBe(true);
    expect(useTtsStore.getState().state).toBe('idle');
    expect(synth).not.toHaveBeenCalled();
  });

  it('cancels a streaming browser response when voice output is stopped', async () => {
    class FakeUtterance {
      lang = '';
      rate = 1;
      onstart: (() => void) | null = null;
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;

      constructor(readonly text: string) {}
    }
    vi.stubGlobal('window', {
      location: { hostname: 'jarvis.example' },
      speechSynthesis: { cancel: vi.fn(), speak: vi.fn() },
      SpeechSynthesisUtterance: FakeUtterance,
    });
    vi.stubGlobal('navigator', { language: 'ru-RU' });
    vi.stubGlobal('SpeechSynthesisUtterance', FakeUtterance);

    const stream = beginBrowserSpeechStream('m1', vi.fn());
    stream!.enqueue('Первое предложение.');
    const completion = stream!.finish();
    useTtsStore.getState().stop();

    await expect(completion).resolves.toBeUndefined();
    expect(useTtsStore.getState().state).toBe('idle');
  });

  it('falls back to browser speech when synthesized audio cannot play', async () => {
    const speechSynthesis = {
      cancel: vi.fn(),
      speak: vi.fn(),
    };
    class FakeUtterance {
      lang = '';
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;

      constructor(readonly text: string) {}
    }
    // Browser speech is enabled only after server audio has been created, so
    // this test exercises the media-error fallback rather than the preferred
    // browser-first path.
    vi.stubGlobal('window', {
      location: { hostname: 'jarvis.example' },
    });
    // Re-stub Audio after replacing window: Vitest's jsdom global aliases
    // window.Audio, so the fake media element must be restored explicitly.
    vi.stubGlobal('Audio', FakeAudio as unknown as typeof Audio);
    vi.stubGlobal('URL', {
      createObjectURL: () => {
        const url = `blob:fake/${++urlCounter}`;
        created.push(url);
        return url;
      },
      revokeObjectURL: (url: string) => {
        revoked.push(url);
      },
    });
    vi.stubGlobal('navigator', { language: 'ru-RU' });
    synth.mockResolvedValue(new Blob(['invalid audio']));

    await useTtsStore.getState().speak('m1', 'Привет, Джарвис');
    expect(FakeAudio.instances).toHaveLength(1);

    const browserWindow = window as unknown as Record<string, unknown>;
    browserWindow.speechSynthesis = speechSynthesis;
    browserWindow.SpeechSynthesisUtterance = FakeUtterance;
    vi.stubGlobal('SpeechSynthesisUtterance', FakeUtterance);
    FakeAudio.instances[0].onerror?.();

    expect(speechSynthesis.speak).toHaveBeenCalledOnce();
    expect(useTtsStore.getState().state).toBe('speaking');
  });

  it('treats browser speech as an available voice backend', async () => {
    class FakeUtterance {}
    vi.stubGlobal('window', {
      location: { hostname: 'jarvis.example' },
      speechSynthesis: { cancel: vi.fn(), speak: vi.fn() },
      SpeechSynthesisUtterance: FakeUtterance,
    });
    health.mockResolvedValue({ available: false });

    await useTtsStore.getState().ensureHealth();

    expect(useTtsStore.getState().available).toBe(true);
  });

  it('ignores empty text', async () => {
    await useTtsStore.getState().speak('m1', '   ');
    expect(synth).not.toHaveBeenCalled();
  });

  it('probes the backend once no matter how many callers ask', () => {
    health.mockResolvedValue({ available: true });

    useTtsStore.getState().ensureHealth();
    useTtsStore.getState().ensureHealth();
    useTtsStore.getState().ensureHealth();

    expect(health).toHaveBeenCalledTimes(1);
  });

  it('shares a pending health probe so autoplay can wait for model loading', async () => {
    const pending = deferred<{ available: boolean }>();
    health.mockReturnValue(pending.promise);

    const first = useTtsStore.getState().ensureHealth();
    const second = useTtsStore.getState().ensureHealth();
    expect(second).toBe(first);
    expect(health).toHaveBeenCalledTimes(1);

    pending.resolve({ available: true });
    await first;
    expect(useTtsStore.getState().available).toBe(true);
  });

  it('retries health after an unavailable response', async () => {
    health.mockResolvedValueOnce({ available: false });
    health.mockResolvedValueOnce({ available: true });

    await useTtsStore.getState().ensureHealth();
    expect(useTtsStore.getState().available).toBe(false);
    await useTtsStore.getState().ensureHealth();

    expect(health).toHaveBeenCalledTimes(2);
    expect(useTtsStore.getState().available).toBe(true);
  });

  it('retries health after a network error', async () => {
    health.mockRejectedValueOnce(new Error('offline'));
    health.mockResolvedValueOnce({ available: true });

    await useTtsStore.getState().ensureHealth();
    expect(useTtsStore.getState().available).toBe(false);
    await useTtsStore.getState().ensureHealth();

    expect(health).toHaveBeenCalledTimes(2);
    expect(useTtsStore.getState().available).toBe(true);
  });
});

describe('autoplay gating', () => {
  it('stays silent when a finished conversation is merely restored', () => {
    expect(
      shouldAutoplayFinishedReply(null, 'chat-1', false, { role: 'assistant', id: 'old' }, null),
    ).toBe(false);
  });

  it('speaks when a stream finishes', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-1', false, { role: 'assistant', id: 'fresh' }, null),
    ).toBe(true);
  });

  it('stays silent while the reply is still streaming', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-1', true, { role: 'assistant', id: 'fresh' }, null),
    ).toBe(false);
  });

  it('never repeats a message it already spoke', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-1', false, { role: 'assistant', id: 'fresh' }, 'fresh'),
    ).toBe(false);
  });

  it('ignores a trailing user message', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-1', false, { role: 'user', id: 'u1' }, null),
    ).toBe(false);
  });

  it('does not speak an old reply when the user switches conversations mid-stream', () => {
    expect(
      shouldAutoplayFinishedReply('chat-1', 'chat-2', true, { role: 'assistant', id: 'old' }, null),
    ).toBe(false);
  });
});
