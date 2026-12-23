import { useState, useRef, useCallback, useEffect } from 'react';
import { Send, Square, Paperclip, Search, ImagePlus, X, AudioLines } from 'lucide-react';
import { toast } from 'sonner';
import { useAppStore, generateId } from '../../lib/store';
import { streamChat, streamResearch } from '../../lib/sse';
import {
  apiFetch,
  fetchSavings,
  generateConversationTitle,
  generateImage,
} from '../../lib/api';
import { listConnectors, getSyncStatus } from '../../lib/connectors-api';
import { serializeToolCallArguments } from '../../lib/tool-call';
import { stripThinkTags } from '../../lib/message-text';
import { beginBrowserSpeechStream, useTtsStore } from '../../lib/tts';
import {
  audioFromCompletionChunk,
  engineFromCompletionChunk,
  resolveChatEngine,
} from '../../lib/chat-telemetry';
import { MicButton } from './MicButton';
import { VoiceChatOverlay, type VoiceChatPhase } from './VoiceChatOverlay';
import { useSpeech } from '../../hooks/useSpeech';
import type {
  ChatMessage,
  ChatAttachment,
  MessageTelemetry,
  ResearchSearchTrace,
  ResearchSource,
  TokenUsage,
  ToolCallInfo,
} from '../../types';

const MAX_CHAT_ATTACHMENTS = 3;
const MAX_IMAGE_BYTES = 20 * 1024 * 1024;
const MAX_DOCUMENT_BYTES = 10 * 1024 * 1024;
const MAX_COMPRESSED_IMAGE_CHARS = 1_000_000;

interface StreamCallbacks {
  onStart?: (messageId: string) => void;
  onContent?: (content: string) => void;
  onFinish?: (content: string) => void;
}

function appendTranscript(current: string, addition: string): string {
  const text = addition.trim();
  if (!text) return current;
  return current.trim() ? `${current.trimEnd()} ${text}` : text;
}

async function prepareAttachment(file: File): Promise<ChatAttachment> {
  if (file.type.startsWith('image/')) {
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      throw new Error(`${file.name}: use a JPG, PNG, or WebP image`);
    }
    if (file.size > MAX_IMAGE_BYTES) {
      throw new Error(`${file.name}: image exceeds the 20 MB limit`);
    }
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, 1024 / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const context = canvas.getContext('2d');
    if (!context) throw new Error('Could not process this image');
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    const dataUrl = canvas.toDataURL('image/jpeg', 0.75);
    if (dataUrl.length > MAX_COMPRESSED_IMAGE_CHARS) {
      throw new Error(`${file.name}: compressed image exceeds the 750 KB limit`);
    }
    return { name: file.name, mimeType: 'image/jpeg', dataUrl };
  }

  if (file.size > MAX_DOCUMENT_BYTES) {
    throw new Error(`${file.name}: file exceeds the 10 MB limit`);
  }
  const form = new FormData();
  form.append('file', file);
  const response = await apiFetch('/v1/files/extract', {
    method: 'POST',
    body: form,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.detail || `Could not read ${file.name}`);
  }
  const extracted = await response.json();
  return {
    name: extracted.name,
    mimeType: file.type || 'application/octet-stream',
    text: extracted.text,
  };
}

async function compressGeneratedImage(dataUrl: string): Promise<ChatAttachment> {
  const blob = await (await fetch(dataUrl)).blob();
  const bitmap = await createImageBitmap(blob);
  const scale = Math.min(1, 1024 / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const context = canvas.getContext('2d');
  if (!context) throw new Error('Could not process the generated image');
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const compressed = canvas.toDataURL('image/jpeg', 0.75);
  if (compressed.length > MAX_COMPRESSED_IMAGE_CHARS) {
    throw new Error('Generated image exceeds the 750 KB storage limit');
  }
  return {
    name: 'generated-image.jpg',
    mimeType: 'image/jpeg',
    dataUrl: compressed,
  };
}

// While Deep Research is toggled on, poll connected sources for sync
// progress so we can surface "Searching over N items — sync in progress"
// next to the toggle. Polling is gated on `enabled` so toggling DR off
// stops the network chatter immediately.
function useResearchCorpusSync(enabled: boolean): {
  syncing: boolean;
  itemsSynced: number;
} {
  const [state, setState] = useState({ syncing: false, itemsSynced: 0 });

  useEffect(() => {
    if (!enabled) {
      setState({ syncing: false, itemsSynced: 0 });
      return;
    }
    let cancelled = false;

    const poll = async () => {
      try {
        const list = await listConnectors();
        const connected = list.filter((c) => c.connected);
        if (connected.length === 0) {
          if (!cancelled) setState({ syncing: false, itemsSynced: 0 });
          return;
        }
        const results = await Promise.all(
          connected.map(async (c) => {
            try {
              return await getSyncStatus(c.connector_id);
            } catch {
              return null;
            }
          }),
        );
        let syncing = false;
        let itemsSynced = 0;
        for (const r of results) {
          if (!r) continue;
          if (r.state === 'syncing') syncing = true;
          itemsSynced += r.items_synced ?? 0;
        }
        if (!cancelled) setState({ syncing, itemsSynced });
      } catch {
        // Network blip — leave previous state intact.
      }
    };

    poll();
    const interval = setInterval(poll, 5000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [enabled]);

  return state;
}

export function InputArea() {
  const [input, setInput] = useState('');
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [imageMode, setImageMode] = useState(false);
  const [isPreparingAttachments, setIsPreparingAttachments] = useState(false);
  const [voiceChatActive, setVoiceChatActive] = useState(false);
  const [voiceChatPhase, setVoiceChatPhase] = useState<VoiceChatPhase>('listening');
  const [voiceChatLastUtterance, setVoiceChatLastUtterance] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const voiceChatTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const voiceChatActiveRef = useRef(false);
  const voiceChatRecordingRef = useRef(false);
  const voiceTurnIdRef = useRef(0);

  const activeId = useAppStore((s) => s.activeId);
  const selectedModel = useAppStore((s) => s.selectedModel);
  const streamState = useAppStore((s) => s.streamState);
  const messages = useAppStore((s) => s.messages);
  const speechEnabled = useAppStore((s) => s.settings.speechEnabled);
  const maxTokens = useAppStore((s) => s.settings.maxTokens);
  const temperature = useAppStore((s) => s.settings.temperature);
  const createConversation = useAppStore((s) => s.createConversation);
  const addMessage = useAppStore((s) => s.addMessage);
  const updateLastAssistant = useAppStore((s) => s.updateLastAssistant);
  const setStreamState = useAppStore((s) => s.setStreamState);
  const resetStream = useAppStore((s) => s.resetStream);
  const modelLoading = useAppStore((s) => s.modelLoading);
  const deepResearch = useAppStore((s) => s.deepResearch);
  const setDeepResearch = useAppStore((s) => s.setDeepResearch);
  const corpusSync = useResearchCorpusSync(deepResearch);
  const isCurrentChatStreaming = streamState.isStreaming && streamState.conversationId === activeId;

  const {
    state: speechState,
    error: speechError,
    available: speechAvailable,
    transcript: speechTranscript,
    supportsLiveTranscription,
    startRecording,
    stopRecording,
  } = useSpeech();
  const ttsState = useTtsStore((s) => s.state);

  // Abort in-flight stream when the user switches models mid-generation.
  // This prevents errors from trying to continue a stream with a stale model.
  const prevModelRef = useRef(selectedModel);
  useEffect(() => {
    if (prevModelRef.current !== selectedModel && streamState.isStreaming) {
      abortRef.current?.abort();
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      resetStream();
      abortRef.current = null;
    }
    prevModelRef.current = selectedModel;
  }, [selectedModel, streamState.isStreaming, resetStream]);

  const micDisabled = !speechEnabled || !speechAvailable || streamState.isStreaming;
  const micReason: 'not-enabled' | 'no-backend' | 'streaming' | undefined =
    !speechEnabled ? 'not-enabled'
    : !speechAvailable ? 'no-backend'
    : streamState.isStreaming ? 'streaming'
    : undefined;
  const visibleInput = speechTranscript
    ? `${input}${input && !/\s$/.test(input) ? ' ' : ''}${speechTranscript}`
    : input;

  useEffect(() => {
    if (speechError) {
      toast.error(speechError, { duration: 8000 });
    }
  }, [speechError]);

  const handleMicClick = useCallback(async () => {
    if (speechState === 'recording') {
      try {
        const text = await stopRecording();
        if (text) {
          setInput((prev) => appendTranscript(prev, text));
        }
      } catch {
        // Error is captured in useSpeech
      }
    } else {
      await startRecording();
    }
  }, [speechState, startRecording, stopRecording]);

  const preventAutoplayAfterStop = useCallback(() => {
    const messages = useAppStore.getState().messages;
    const last = messages[messages.length - 1];
    if (last?.role === 'assistant') useTtsStore.getState().markAutoSpoken(last.id);
  }, []);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    const maxHeight = window.matchMedia('(max-width: 767px)').matches ? 160 : 200;
    el.style.height = Math.min(el.scrollHeight, maxHeight) + 'px';
  }, [input]);

  const stopStreaming = useCallback(() => {
    preventAutoplayAfterStop();
    abortRef.current?.abort();
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    resetStream();
  }, [preventAutoplayAfterStop, resetStream]);

  const sendMessage = useCallback(async (
    providedText?: string,
    streamCallbacks?: StreamCallbacks,
    // Set when an edited message is sent again; the typed draft is kept.
    resend?: { attachments: NonNullable<ChatMessage['attachments']> },
  ) => {
    const text = (providedText ?? input).trim();
    if ((!text && (resend?.attachments ?? attachments).length === 0) || streamState.isStreaming) return;
    if (!resend && imageMode && !text) {
      toast.error('Describe the image you want to create');
      return;
    }
    if (!selectedModel) {
      toast.error('Pick a model first (⌘K)');
      return;
    }
    const content = text || (
      (resend?.attachments ?? attachments).some((attachment) => attachment.dataUrl)
        ? 'Please describe the attached image.'
        : 'Please analyze the attached file.'
    );
    const wasImageMode = !resend && imageMode;
    const messageAttachments = resend?.attachments ?? attachments;
    const researchRequest = deepResearch && messageAttachments.length === 0 && !wasImageMode;

    if (!resend) {
      setInput('');
      setAttachments([]);
      setImageMode(false);
    }

    let convId = activeId;
    if (!convId) {
      convId = createConversation(selectedModel);
    }
    const isFirstTurn = !useAppStore.getState().messages.some(
      (message) => message.role === 'user',
    );
    const firstMessage = content.trim();
    const provisionalTitle =
      firstMessage.slice(0, 50) + (firstMessage.length > 50 ? '...' : '');
    if (isFirstTurn) {
      useAppStore.getState().renameConversation(
        convId,
        provisionalTitle,
        'New chat',
      );
    }
    const hasImageInput = messageAttachments.some((attachment) => attachment.dataUrl);
    const isCodeTask =
      /\b(code|program|script|debug|refactor|function|код|программ|скрипт|отлад)/i
        .test(content);

    const userMsg: ChatMessage = {
      id: generateId(),
      role: 'user',
      content,
      timestamp: Date.now(),
      attachments: messageAttachments.length ? messageAttachments : undefined,
    };
    addMessage(convId, userMsg);

    // Build API messages before adding assistant placeholder
    const currentMessages = useAppStore.getState().messages;
    const apiMessages = currentMessages.map((m) => {
      const fileText = m.attachments
        ?.filter((attachment) => attachment.text)
        .map((attachment) => `[Attached file: ${attachment.name}]\n${attachment.text}`)
        .join('\n\n');
      const images = m.attachments?.filter((attachment) => attachment.dataUrl) ?? [];
      return {
        role: m.role,
        content: [m.content, fileText].filter(Boolean).join('\n\n'),
        ...(images.length
          ? {
              images: images.map((attachment) => attachment.dataUrl!.split(',')[1]),
              image_mime_types: images.map((attachment) => attachment.mimeType),
            }
          : {}),
      };
    });

    const assistantMsg: ChatMessage = {
      id: generateId(),
      role: 'assistant',
      content: '',
      timestamp: Date.now(),
      isResearch: researchRequest || undefined,
    };
    addMessage(convId, assistantMsg);
    streamCallbacks?.onStart?.(assistantMsg.id);

    // Start streaming
    const startTime = Date.now();
    const timer = setInterval(() => {
      setStreamState({ elapsedMs: Date.now() - startTime });
    }, 100);
    timerRef.current = timer;

    const controller = new AbortController();
    abortRef.current = controller;

    let accumulatedContent = '';
    let usage: TokenUsage | undefined;
    let complexity: { score: number; tier: string; suggested_max_tokens: number } | undefined;
    let audioMeta: { url: string } | undefined;
    let routedEngine: string | undefined;
    const toolCalls: ToolCallInfo[] = [];
    const researchTraces: ResearchSearchTrace[] = [];
    const researchSourcesByRef = new Map<number, ResearchSource>();
    const flushSources = () =>
      Array.from(researchSourcesByRef.values()).sort((a, b) => a.ref - b.ref);
    let lastFlush = 0;
    let ttftMs: number | undefined;
    let responseFailed = false;
    let researchFailed = false;

    setStreamState({
      conversationId: convId,
      isStreaming: true,
      phase: wasImageMode
        ? 'Creating image...'
        : researchRequest
          ? 'Researching...'
          : hasImageInput
            ? 'Analyzing image...'
            : isCodeTask
              ? 'Reviewing your code...'
              : 'Thinking through your request...',
      elapsedMs: 0,
      activeToolCalls: [],
      content: '',
    });
    useAppStore.getState().addLogEntry({
      timestamp: Date.now(),
      level: 'info',
      category: 'chat',
      message: imageMode
        ? `Image request: "${content.slice(0, 80)}${content.length > 80 ? '...' : ''}"`
        : researchRequest
        ? `Research: "${content.slice(0, 80)}${content.length > 80 ? '...' : ''}"`
        : `Request: "${content.slice(0, 80)}${content.length > 80 ? '...' : ''}" → ${selectedModel}`,
    });

    try {
      if (imageMode) {
        const generated = await generateImage(content);
        const generatedAttachment = await compressGeneratedImage(
          `data:${generated.mime_type};base64,${generated.image}`,
        );
        accumulatedContent = 'Image generated.';
        updateLastAssistant(
          convId,
          accumulatedContent,
          undefined,
          undefined,
          undefined,
          undefined,
          undefined,
          undefined,
          [generatedAttachment],
        );
      } else if (researchRequest) {
        for await (const ev of streamResearch(
          content,
          selectedModel,
          controller.signal,
        )) {
          if (ev.type === 'search_call') {
            const trace: ResearchSearchTrace = {
              id: generateId(),
              query: ev.arguments?.query ?? '',
              person: ev.arguments?.person,
              timeRange: ev.arguments?.time_range,
              status: 'pending',
            };
            researchTraces.push(trace);
            setStreamState({ phase: `Searching: ${trace.query}` });
            updateLastAssistant(
              convId,
              accumulatedContent,
              undefined,
              undefined,
              undefined,
              undefined,
              [...researchTraces],
              flushSources(),
            );
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(),
              level: 'info',
              category: 'tool',
              message: `Search: "${trace.query}"${trace.person ? ` (person: ${trace.person})` : ''}`,
            });
          } else if (ev.type === 'search_result') {
            const pending = [...researchTraces].reverse().find((t) => t.status === 'pending');
            if (pending) {
              pending.status = 'complete';
              pending.numHits = ev.num_hits;
              pending.topTitles = ev.top_titles;
            }
            if (ev.sources) {
              for (const src of ev.sources) {
                if (src && typeof src.ref === 'number' && !researchSourcesByRef.has(src.ref)) {
                  researchSourcesByRef.set(src.ref, src);
                }
              }
            }
            updateLastAssistant(
              convId,
              accumulatedContent,
              undefined,
              undefined,
              undefined,
              undefined,
              [...researchTraces],
              flushSources(),
            );
          } else if (ev.type === 'synthesis') {
            if (!ttftMs) ttftMs = Date.now() - startTime;
            accumulatedContent += ev.text;
            streamCallbacks?.onContent?.(accumulatedContent);
            setStreamState({ content: accumulatedContent, phase: '' });
            const now = Date.now();
            if (now - lastFlush >= 80) {
              updateLastAssistant(
                convId,
                accumulatedContent,
                undefined,
                undefined,
                undefined,
                undefined,
                [...researchTraces],
                flushSources(),
              );
              lastFlush = now;
            }
          } else if (ev.type === 'system_metrics') {
            // Live GPU sample — feed straight to the System panel so Power
            // (W) and Energy (kJ) tick up in real time as the agent runs.
            useAppStore.getState().setLiveEnergy({
              power_w: ev.power_w,
              energy_j: ev.energy_j,
              duration_s: ev.duration_s,
            });
          } else if (ev.type === 'error') {
            // Backend setup/worker failure (Ollama down, planner model
            // missing, KnowledgeStore locked, etc.). Without surfacing the
            // message, the user sees only the generic "No response was
            // generated" fallback and has no way to self-diagnose.
            const msg = ev.message || 'Research failed (no detail provided)';
            researchFailed = true;
            accumulatedContent = accumulatedContent
              ? `${accumulatedContent}\n\n**Research stopped:** ${msg}`
              : `**Research failed:** ${msg}`;
            setStreamState({ content: accumulatedContent, phase: '' });
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(),
              level: 'error',
              category: 'chat',
              message: `Deep Research error: ${msg}`,
            });
            toast.error(msg, { duration: 8000 });
          } else if (ev.type === 'done') {
            if (ev.usage) {
              usage = {
                prompt_tokens: ev.usage.prompt_tokens ?? 0,
                completion_tokens: ev.usage.completion_tokens ?? 0,
                total_tokens:
                  ev.usage.total_tokens ??
                  (ev.usage.prompt_tokens ?? 0) +
                    (ev.usage.completion_tokens ?? 0),
              };
              // Optimistically roll this research turn into the session
              // counters so the Session panel updates the moment the
              // stream finishes, regardless of how /v1/savings aggregates
              // research telemetry server-side.
              useAppStore.getState().incrementSavings(usage);
            }
            // Hold the final live numbers visible for a beat so the panel
            // doesn't flash to 0 between the SSE close and the next
            // /v1/telemetry/energy poll picking up the persisted record.
            window.setTimeout(() => {
              useAppStore.getState().setLiveEnergy(null);
            }, 1500);
            break;
          }
        }
      } else {
      for await (const sseEvent of streamChat(
        { model: selectedModel, messages: apiMessages, stream: true, temperature, max_tokens: maxTokens },
        controller.signal,
      )) {
        const eventName = sseEvent.event;

        if (eventName === 'agent_turn_start') {
          setStreamState({
            phase: hasImageInput
              ? 'Analyzing image...'
              : isCodeTask
                ? 'Reviewing your code...'
                : 'Thinking through your request...',
          });
        } else if (eventName === 'inference_start') {
          setStreamState({
            phase: hasImageInput
              ? 'Analyzing image...'
              : isCodeTask
                ? 'Writing code...'
                : 'Generating...',
          });
          useAppStore.getState().addLogEntry({
            timestamp: Date.now(), level: 'info', category: 'chat',
            message: `Generating with ${selectedModel}...`,
          });
        } else if (eventName === 'tool_call_start') {
          try {
            const data = JSON.parse(sseEvent.data);
            const tc: ToolCallInfo = {
              id: generateId(),
              tool: data.tool,
              arguments: serializeToolCallArguments(data.arguments),
              status: 'running',
            };
            toolCalls.push(tc);
            setStreamState({
              phase: `Calling ${data.tool}...`,
              activeToolCalls: [...toolCalls],
            });
            updateLastAssistant(convId, accumulatedContent, [...toolCalls]);
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(), level: 'info', category: 'tool',
              message: `Calling ${data.tool}(${serializeToolCallArguments(data.arguments)})`,
            });
          } catch {}
        } else if (eventName === 'tool_call_end') {
          try {
            const data = JSON.parse(sseEvent.data);
            const tc = toolCalls.find(
              (t) => t.tool === data.tool && t.status === 'running',
            );
            if (tc) {
              tc.status = data.success ? 'success' : 'error';
              tc.latency = data.latency;
              tc.result = data.result;
            }
            setStreamState({
              phase: 'Generating...',
              activeToolCalls: [...toolCalls],
            });
            updateLastAssistant(convId, accumulatedContent, [...toolCalls]);
          } catch {}
        } else {
          try {
            const data = JSON.parse(sseEvent.data);
            const delta = data.choices?.[0]?.delta;
            if (data.usage) usage = data.usage;
            if (data.complexity) complexity = data.complexity;
            audioMeta = audioFromCompletionChunk(data) ?? audioMeta;
            routedEngine = engineFromCompletionChunk(data) ?? routedEngine;
            if (delta?.content) {
              if (!ttftMs) ttftMs = Date.now() - startTime;
              accumulatedContent += delta.content;
              streamCallbacks?.onContent?.(accumulatedContent);
              setStreamState({ content: accumulatedContent, phase: '' });

              const now = Date.now();
              if (now - lastFlush >= 80) {
                updateLastAssistant(
                  convId,
                  accumulatedContent,
                  toolCalls.length > 0 ? [...toolCalls] : undefined,
                );
                lastFlush = now;
              }
            }
            if (data.choices?.[0]?.finish_reason === 'stop') break;
          } catch {}
        }
      }
      }
    } catch (err: any) {
      responseFailed = true;
      if (err.name === 'AbortError') {
        // User cancelled or model switch — keep whatever was accumulated
        if (!accumulatedContent) accumulatedContent = '(Generation stopped)';
      } else {
        const errMsg = err?.message || String(err);
        accumulatedContent =
          accumulatedContent || `Error: ${errMsg}`;
        useAppStore.getState().addLogEntry({
          timestamp: Date.now(), level: 'error', category: 'chat',
          message: `Stream error: ${errMsg}`,
        });
      }
      // If we tore out mid-research, make sure the live System panel
      // numbers don't get stuck on the last sample.
      useAppStore.getState().setLiveEnergy(null);
    } finally {
      if (!accumulatedContent) {
        accumulatedContent = 'No response was generated. Please try again.';
      }
      streamCallbacks?.onFinish?.(accumulatedContent);
      const totalMs = Date.now() - startTime;
      const appState = useAppStore.getState();
      const selectedOwner = appState.models.find((m) => m.id === selectedModel)?.owned_by;
      const engineLabel = resolveChatEngine({
        routedEngine,
        serverEngine: appState.serverInfo?.engine,
        selectedModel,
        selectedOwner,
      });
      const telemetry: MessageTelemetry = {
        engine: engineLabel,
        model_id: selectedModel,
        total_ms: totalMs,
        ttft_ms: ttftMs,
        tokens_per_sec: usage?.completion_tokens
          ? usage.completion_tokens / (totalMs / 1000)
          : undefined,
        complexity_score: complexity?.score,
        complexity_tier: complexity?.tier,
        suggested_max_tokens: complexity?.suggested_max_tokens,
      };
      // audioMeta comes from the completion itself, above: the server sets it
      // only when this run produced audio.

      updateLastAssistant(
        convId,
        accumulatedContent,
        toolCalls.length > 0 ? toolCalls : undefined,
        usage,
        telemetry,
        audioMeta,
        researchTraces.length > 0 ? researchTraces : undefined,
        researchSourcesByRef.size > 0 ? flushSources() : undefined,
      );
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      resetStream();
      useAppStore.getState().addLogEntry({
        timestamp: Date.now(), level: 'info', category: 'chat',
        message: `Response: ${accumulatedContent.length} chars`,
      });
      abortRef.current = null;

      // Research path updates session counters optimistically from the
      // `done` event's usage payload — re-fetching here would overwrite
      // it with a potentially stale snapshot if the server's research
      // telemetry hasn't been merged into /v1/savings yet.
      if (!researchRequest) {
        fetchSavings()
          .then((data) => useAppStore.getState().setSavings(data))
          .catch(() => {});
      }

      if (
        isFirstTurn
        && !responseFailed
        && !researchFailed
        && accumulatedContent !== 'No response was generated. Please try again.'
      ) {
        void generateConversationTitle(selectedModel, content, accumulatedContent)
          .then((title) => {
            useAppStore.getState().renameConversation(
              convId,
              title,
              provisionalTitle,
            );
          })
          .catch((error: unknown) => {
            useAppStore.getState().addLogEntry({
              timestamp: Date.now(),
              level: 'warn',
              category: 'chat',
              message: `Could not generate a chat title: ${
                error instanceof Error ? error.message : String(error)
              }`,
            });
          });
      }
    }
  }, [
    input,
    attachments,
    imageMode,
    activeId,
    selectedModel,
    streamState.isStreaming,
    createConversation,
    addMessage,
    updateLastAssistant,
    setStreamState,
    resetStream,
    deepResearch,
    temperature,
    maxTokens,
  ]);

  useEffect(() => {
    const onResend = (event: Event) => {
      const { messageId, text } = (event as CustomEvent<{ messageId: string; text: string }>).detail;
      const state = useAppStore.getState();
      const original = state.messages.find((m) => m.id === messageId);
      if (!original || !state.activeId) return;
      if (state.streamState.isStreaming || !selectedModel) {
        toast.error('Wait for the current reply to finish and pick a model.');
        return;
      }
      state.truncateFrom(state.activeId, messageId);
      void sendMessage(text, undefined, { attachments: original.attachments ?? [] });
    };
    window.addEventListener('jarvis:resend', onResend);
    return () => window.removeEventListener('jarvis:resend', onResend);
  }, [sendMessage, selectedModel]);


  const endVoiceChat = useCallback(() => {
    voiceTurnIdRef.current += 1;
    if (isCurrentChatStreaming) {
      preventAutoplayAfterStop();
      abortRef.current?.abort();
    }
    voiceChatActiveRef.current = false;
    setVoiceChatActive(false);
    setVoiceChatPhase('listening');
    setVoiceChatLastUtterance('');
    useTtsStore.getState().setVoiceChatActive(false);
    useTtsStore.getState().stop();
    if (voiceChatTimerRef.current) {
      clearTimeout(voiceChatTimerRef.current);
      voiceChatTimerRef.current = null;
    }

    if (voiceChatRecordingRef.current) {
      voiceChatRecordingRef.current = false;
      void stopRecording()
        .then((text) => {
          if (text) setInput((current) => appendTranscript(current, text));
        })
        .catch(() => {});
    }
  }, [isCurrentChatStreaming, preventAutoplayAfterStop, stopRecording]);

  const resumeVoiceChat = useCallback(async () => {
    if (!voiceChatActiveRef.current || voiceChatRecordingRef.current) return;
    setVoiceChatLastUtterance('');
    setVoiceChatPhase('listening');
    voiceChatRecordingRef.current = true;
    const started = await startRecording();
    if (!voiceChatActiveRef.current) {
      voiceChatRecordingRef.current = false;
      if (started) await stopRecording().catch(() => {});
      return;
    }
    voiceChatRecordingRef.current = started;
    if (!started) endVoiceChat();
  }, [startRecording, stopRecording, endVoiceChat]);

  const processVoiceTurn = useCallback(async (text: string) => {
    if (!voiceChatActiveRef.current) return;
    if (!text.trim()) {
      await resumeVoiceChat();
      return;
    }

    const turnId = ++voiceTurnIdRef.current;
    setVoiceChatLastUtterance(text.trim());
    setVoiceChatPhase('thinking');
    const speechStreamRef: {
      current: ReturnType<typeof beginBrowserSpeechStream>;
    } = { current: null };
    let visibleSpeechLength = 0;
    let speechBuffer = '';
    const drainSpeechBuffer = (force = false) => {
      const speechStream = speechStreamRef.current;
      if (!speechStream) return;

      // Punctuation is a boundary on its own; don't wait for a following
      // whitespace token, which can arrive noticeably later from SSE.
      const sentenceEnd = /[.!?…]+(?:["'»)]*)/;
      while (speechBuffer.trim()) {
        const match = sentenceEnd.exec(speechBuffer);
        if (match && match.index !== undefined) {
          const end = match.index + match[0].length;
          const sentence = speechBuffer.slice(0, end);
          speechBuffer = speechBuffer.slice(end).replace(/^\s+/, '');
          if (sentence.trim()) speechStream.enqueue(sentence);
          continue;
        }

        // Long unpunctuated output is spoken in manageable pieces instead of
        // being held until the model finishes the whole response.
        if (speechBuffer.length > 140 || force) {
          const limit = force ? Math.min(140, speechBuffer.length) : 140;
          let cut = speechBuffer.lastIndexOf(' ', limit);
          if (cut < 70) cut = speechBuffer.indexOf(' ', limit);
          if (cut < 0) {
            if (!force) break;
            cut = Math.min(limit, speechBuffer.length);
          }
          const chunk = speechBuffer.slice(0, cut).trim();
          speechBuffer = speechBuffer.slice(cut).replace(/^\s+/, '');
          if (chunk) speechStream.enqueue(chunk);
          continue;
        }
        break;
      }
    };

    const queueStreamText = (content: string) => {
      const speechStream = speechStreamRef.current;
      if (!speechStream) return;
      if (/<think>/i.test(content) && !/<\/think>/i.test(content)) return;

      const visibleContent = stripThinkTags(content);
      if (visibleContent.length < visibleSpeechLength) return;
      speechBuffer += visibleContent.slice(visibleSpeechLength);
      visibleSpeechLength = visibleContent.length;
      drainSpeechBuffer();
    };

    await sendMessage(text, {
      onStart: (messageId) => {
        speechStreamRef.current = beginBrowserSpeechStream(messageId, () => {
          setVoiceChatPhase('speaking');
        });
      },
      onContent: queueStreamText,
      onFinish: (content) => {
        const speechStream = speechStreamRef.current;
        if (!speechStream) return;
        queueStreamText(content);
        drainSpeechBuffer(true);
        if (speechBuffer.trim()) speechStream.enqueue(speechBuffer.trim());
        speechBuffer = '';
        void speechStream.finish();
      },
    });
    const speechStream = speechStreamRef.current;
    if (!voiceChatActiveRef.current) return;
    if (turnId !== voiceTurnIdRef.current) {
      await resumeVoiceChat();
      return;
    }

    const messages = useAppStore.getState().messages;
    const latest = messages[messages.length - 1];
    if (!latest || latest.role !== 'assistant' || !latest.content.trim()) {
      await resumeVoiceChat();
      return;
    }

    if (speechStream?.hasQueuedText) {
      const tts = useTtsStore.getState();
      if (tts.error) toast.error(tts.error, { duration: 8000 });
      if (tts.state === 'idle') {
        await resumeVoiceChat();
      } else {
        setVoiceChatPhase('speaking');
      }
      return;
    }

    const tts = useTtsStore.getState();
    await tts.speak(latest.id, stripThinkTags(latest.content));
    if (!voiceChatActiveRef.current) return;
    if (turnId !== voiceTurnIdRef.current) {
      await resumeVoiceChat();
      return;
    }

    const currentTts = useTtsStore.getState();
    if (currentTts.state === 'speaking') {
      setVoiceChatPhase('speaking');
    } else {
      if (currentTts.error) toast.error(currentTts.error, { duration: 8000 });
      await resumeVoiceChat();
    }
  }, [resumeVoiceChat, sendMessage]);

  const interruptVoiceResponse = useCallback(() => {
    voiceTurnIdRef.current += 1;
    if (isCurrentChatStreaming) {
      preventAutoplayAfterStop();
      abortRef.current?.abort();
    }
    useTtsStore.getState().stop();
  }, [isCurrentChatStreaming, preventAutoplayAfterStop]);

  const sendVoiceRecording = useCallback(async () => {
    if (!voiceChatActiveRef.current || !voiceChatRecordingRef.current) return;
    voiceChatRecordingRef.current = false;
    const turnId = voiceTurnIdRef.current;
    setVoiceChatPhase('thinking');
    try {
      const text = await stopRecording();
      if (!voiceChatActiveRef.current) {
        if (text) setInput((current) => appendTranscript(current, text));
        return;
      }
      if (turnId !== voiceTurnIdRef.current) {
        await resumeVoiceChat();
        return;
      }
      await processVoiceTurn(text);
    } catch (err) {
      if (voiceChatActiveRef.current) {
        toast.error(err instanceof Error ? err.message : 'Transcription failed');
        await resumeVoiceChat();
      }
    }
  }, [processVoiceTurn, resumeVoiceChat, stopRecording]);

  const startVoiceChat = useCallback(async () => {
    if (!selectedModel) {
      toast.error('Pick a model first (⌘K)');
      return;
    }
    if (
      streamState.isStreaming
      || modelLoading
      || !speechAvailable
      || speechState !== 'idle'
    ) return;

    const started = await startRecording();
    if (!started) return;

    voiceChatActiveRef.current = true;
    voiceChatRecordingRef.current = true;
    setVoiceChatActive(true);
    setVoiceChatLastUtterance('');
    setVoiceChatPhase('listening');
    useTtsStore.getState().setVoiceChatActive(true);
    await useTtsStore.getState().ensureHealth();
    if (!useTtsStore.getState().available) {
      toast.error('Voice output is unavailable in this browser');
      endVoiceChat();
    }
  }, [
    endVoiceChat,
    modelLoading,
    selectedModel,
    speechAvailable,
    speechState,
    startRecording,
    streamState.isStreaming,
  ]);

  useEffect(() => {
    if (
      !voiceChatActive
      || voiceChatPhase !== 'listening'
      || !supportsLiveTranscription
      || speechState !== 'recording'
      || !speechTranscript.trim()
    ) {
      return;
    }

    if (voiceChatTimerRef.current) clearTimeout(voiceChatTimerRef.current);
    voiceChatTimerRef.current = setTimeout(() => {
      void sendVoiceRecording();
    }, 1100);

    return () => {
      if (voiceChatTimerRef.current) {
        clearTimeout(voiceChatTimerRef.current);
        voiceChatTimerRef.current = null;
      }
    };
  }, [
    sendVoiceRecording,
    speechState,
    speechTranscript,
    supportsLiveTranscription,
    voiceChatActive,
    voiceChatPhase,
  ]);

  useEffect(() => {
    if (
      voiceChatActive
      && voiceChatPhase === 'speaking'
      && ttsState === 'idle'
      && !isCurrentChatStreaming
    ) {
      void resumeVoiceChat();
    }
  }, [
    isCurrentChatStreaming,
    resumeVoiceChat,
    ttsState,
    voiceChatActive,
    voiceChatPhase,
  ]);

  useEffect(() => () => {
    voiceChatActiveRef.current = false;
    useTtsStore.getState().setVoiceChatActive(false);
    if (voiceChatTimerRef.current) clearTimeout(voiceChatTimerRef.current);
    if (voiceChatRecordingRef.current) {
      voiceChatRecordingRef.current = false;
      void stopRecording().catch(() => {});
    }
  }, [stopRecording]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  };

  const handleFilesSelected = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const inputElement = event.currentTarget;
    const selected = Array.from(inputElement.files ?? []);
    if (selected.length > 0 && deepResearch) setDeepResearch(false);
    const remaining = MAX_CHAT_ATTACHMENTS - attachments.length;
    if (selected.length > remaining) {
      toast.error(`You can attach up to ${MAX_CHAT_ATTACHMENTS} files per message`);
    }
    const ready: ChatAttachment[] = [];
    setIsPreparingAttachments(true);
    try {
      for (const file of selected.slice(0, remaining)) {
        try {
          ready.push(await prepareAttachment(file));
        } catch (error) {
          toast.error(error instanceof Error ? error.message : `Could not read ${file.name}`);
        }
      }
    } finally {
      setIsPreparingAttachments(false);
    }
    setAttachments((current) => [...current, ...ready].slice(0, MAX_CHAT_ATTACHMENTS));
    inputElement.value = '';
  };

  return (
    <div className="px-4 pb-4 pt-2 max-md:px-3 max-md:pb-1.5 max-md:pt-1" style={{ maxWidth: 'var(--chat-max-width)', margin: '0 auto', width: '100%' }}>
      <div className="mb-2 flex flex-col gap-1">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              setDeepResearch(!deepResearch);
              if (!deepResearch) setImageMode(false);
            }}
            disabled={streamState.isStreaming || imageMode || attachments.length > 0}
            aria-pressed={deepResearch}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs transition-colors cursor-pointer disabled:cursor-default disabled:opacity-50"
            style={{
              background: deepResearch ? 'var(--color-accent-subtle)' : 'transparent',
              border: `1px solid ${deepResearch ? 'var(--color-accent)' : 'var(--color-border)'}`,
              color: deepResearch ? 'var(--color-accent)' : 'var(--color-text-tertiary)',
            }}
            title={deepResearch ? 'Deep Research: on' : 'Deep Research: off'}
          >
            <Search size={12} />
            Deep Research
          </button>
          <button
            type="button"
            onClick={() => {
              setImageMode(!imageMode);
              if (!imageMode) {
                setDeepResearch(false);
                if (attachments.length) {
                  setAttachments([]);
                  toast.info('Image generation uses a text prompt; attachments were removed.');
                }
              }
            }}
            disabled={streamState.isStreaming}
            aria-pressed={imageMode}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs transition-colors cursor-pointer disabled:cursor-default disabled:opacity-50"
            style={{
              background: imageMode ? 'var(--color-accent-subtle)' : 'transparent',
              border: `1px solid ${imageMode ? 'var(--color-accent)' : 'var(--color-border)'}`,
              color: imageMode ? 'var(--color-accent)' : 'var(--color-text-tertiary)',
            }}
            title={imageMode ? 'Image creation: on' : 'Create an image'}
          >
            <ImagePlus size={12} />
            Create image
          </button>
        </div>
        {deepResearch && corpusSync.syncing && corpusSync.itemsSynced > 0 && (
          <div
            className="text-[11px] leading-snug"
            style={{ color: 'var(--color-text-tertiary)' }}
          >
            Searching over{' '}
            <span key={corpusSync.itemsSynced} className="sync-bump" style={{ color: 'var(--color-text-secondary)' }}>
              {corpusSync.itemsSynced.toLocaleString()}
            </span>{' '}
            items — sync in progress, results will improve as more data is indexed.
          </div>
        )}
      </div>
      {attachments.length > 0 && (
        <div className="flex flex-wrap gap-2 mb-2">
          {attachments.map((attachment, index) => (
            <div
              key={`${attachment.name}-${index}`}
              className="flex items-center gap-2 rounded-lg px-2 py-1 text-xs"
              style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text-secondary)' }}
            >
              {attachment.dataUrl && (
                <img src={attachment.dataUrl} alt="" className="w-8 h-8 object-cover rounded" />
              )}
              <span className="max-w-40 truncate">{attachment.name}</span>
              <button
                type="button"
                onClick={() => setAttachments((current) => current.filter((_, i) => i !== index))}
                className="cursor-pointer"
                title={`Remove ${attachment.name}`}
                aria-label={`Remove ${attachment.name}`}
              >
                <X size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
      <div
        className="flex items-center gap-2 rounded-2xl px-4 py-3 transition-shadow max-md:gap-1 max-md:rounded-xl max-md:px-2 max-md:py-1.5"
        style={{
          background: 'var(--color-input-bg)',
          border: '1px solid var(--color-input-border)',
          boxShadow: 'var(--shadow-sm)',
        }}
      >
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept="image/jpeg,image/png,image/webp,.txt,.md,.csv,.json,.pdf,.docx"
          className="hidden"
          onChange={handleFilesSelected}
        />
        <button
          type="button"
          onClick={() => fileInputRef.current?.click()}
          disabled={streamState.isStreaming || modelLoading || imageMode || isPreparingAttachments || attachments.length >= MAX_CHAT_ATTACHMENTS}
          className="p-2 rounded-xl transition-colors shrink-0 cursor-pointer disabled:opacity-30"
          title="Attach images or documents"
          aria-label="Attach images or documents"
        >
          <Paperclip size={16} />
        </button>
        <textarea
          ref={textareaRef}
          value={visibleInput}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={selectedModel ? (imageMode ? 'Describe the image to create...' : 'Message Jarvis...') : 'Pick a model first (⌘K)...'}
          rows={1}
          className="flex-1 bg-transparent outline-none resize-none text-sm leading-relaxed max-h-[200px] max-md:max-h-[160px]"
          style={{ color: 'var(--color-text)' }}
          readOnly={speechState === 'recording'}
          disabled={streamState.isStreaming || modelLoading}
        />
        {isCurrentChatStreaming ? (
          <button
            onClick={stopStreaming}
            className="p-2 rounded-xl transition-colors shrink-0 cursor-pointer"
            style={{ background: 'var(--color-error)', color: 'var(--color-on-accent)' }}
            title="Stop generating"
          >
            <Square size={16} />
          </button>
        ) : (
          <div className="flex items-center gap-1">
            <MicButton
              state={speechState}
              onClick={handleMicClick}
              disabled={micDisabled}
              reason={micReason}
            />
            <button
              type="button"
              onClick={startVoiceChat}
              disabled={!speechAvailable || !selectedModel || streamState.isStreaming || modelLoading || speechState !== 'idle'}
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition-transform cursor-pointer disabled:cursor-default disabled:opacity-35 hover:scale-105"
              style={{
                background: 'linear-gradient(135deg, var(--color-accent), #6f5cff)',
                color: 'white',
                boxShadow: '0 0 18px color-mix(in srgb, var(--color-accent) 35%, transparent)',
              }}
              title="Start voice chat"
              aria-label="Start voice chat"
            >
              <AudioLines size={17} />
            </button>
            <button
              onClick={() => { void sendMessage(); }}
              disabled={streamState.isStreaming || isPreparingAttachments || (!input.trim() && attachments.length === 0) || modelLoading || !selectedModel}
              title={selectedModel ? 'Send message' : 'Pick a model first (⌘K)'}
              className="p-2 rounded-xl transition-colors shrink-0 cursor-pointer disabled:opacity-30 disabled:cursor-default"
              style={{
                background: input.trim() || attachments.length ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                color: input.trim() || attachments.length ? 'white' : 'var(--color-text-tertiary)',
              }}
            >
              <Send size={16} />
            </button>
          </div>
        )}
      </div>
      <div className="flex items-center justify-center mt-2 text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
        <span>
          <kbd className="font-mono">Enter</kbd> to send &middot;{' '}
          <kbd className="font-mono">Shift+Enter</kbd> for new line
        </span>
      </div>
      {voiceChatActive && (
        <VoiceChatOverlay
          phase={voiceChatPhase}
          transcript={speechTranscript || voiceChatLastUtterance}
          supportsLiveTranscription={supportsLiveTranscription}
          onSendRecording={sendVoiceRecording}
          onInterrupt={interruptVoiceResponse}
          onEnd={endVoiceChat}
        />
      )}
    </div>
  );
}
