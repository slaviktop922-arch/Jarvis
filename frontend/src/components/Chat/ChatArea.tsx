import { useRef, useEffect, useState } from 'react';
import { useNavigate } from 'react-router';
import { MessageBubble } from './MessageBubble';
import { InputArea } from './InputArea';
import { StreamingDots } from './StreamingDots';
import { useAppStore } from '../../lib/store';
import { shouldAutoplayFinishedReply, useTtsStore } from '../../lib/tts';
import { advanceTypewriter, stripThinkTags } from '../../lib/message-text';
import { Sparkles, Database, MessageSquare, X } from 'lucide-react';
import { listConnectors } from '../../lib/connectors-api';
import { apiFetch } from '../../lib/api';


type GitHubPermissionRequest = { id: string; repository: string; scope: 'read' | 'write' | 'actions' };

function getGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

export function ChatArea() {
  const activeId = useAppStore((s) => s.activeId);
  const messages = useAppStore((s) => s.messages);
  const streamState = useAppStore((s) => s.streamState);

  const navigate = useNavigate();
  const listRef = useRef<HTMLDivElement>(null);
  const shouldAutoScroll = useRef(true);
  const wasStreaming = useRef(false);
  const lastScrollTop = useRef(0);

  const isCurrentChatStreaming =
    streamState.isStreaming && streamState.conversationId === activeId;

  const lastMessage = messages[messages.length - 1];

  const liveTarget =
    isCurrentChatStreaming && lastMessage?.role === 'assistant'
      ? streamState.content
      : '';

  const [streamedDisplay, setStreamedDisplay] = useState('');
  const [streamedMessageId, setStreamedMessageId] = useState<string | null>(null);

  const streamedConversationId = useRef<string | null>(null);
  const streamedDisplayRef = useRef('');
  const streamedMessageIdRef = useRef<string | null>(null);
  const liveTargetRef = useRef('');

  liveTargetRef.current = liveTarget;

  const completedTargetRef = useRef('');
  completedTargetRef.current =
    !isCurrentChatStreaming &&
    lastMessage?.role === 'assistant' &&
    streamedMessageIdRef.current === lastMessage.id
      ? lastMessage.content
      : '';

  useEffect(() => {
    if (isCurrentChatStreaming && lastMessage?.role === 'assistant') {
      if (
        streamedConversationId.current !== activeId ||
        streamedMessageIdRef.current !== lastMessage.id
      ) {
        streamedConversationId.current = activeId;
        streamedMessageIdRef.current = lastMessage.id;
        streamedDisplayRef.current = '';
        setStreamedDisplay('');
        setStreamedMessageId(lastMessage.id);
      }

      return;
    }

    if (
      streamedConversationId.current === activeId &&
      streamedMessageIdRef.current === lastMessage?.id &&
      lastMessage?.role === 'assistant'
    ) {
      return;
    }

    if (streamedConversationId.current !== activeId) {
      streamedConversationId.current = activeId;
      streamedMessageIdRef.current = null;
      streamedDisplayRef.current = '';
      setStreamedDisplay('');
      setStreamedMessageId(null);
    }
  }, [
    activeId,
    isCurrentChatStreaming,
    lastMessage?.id,
    lastMessage?.role,
  ]);

  const typingSpeed = useAppStore((s) => s.settings.typingSpeed);

  useEffect(() => {
    if (!isCurrentChatStreaming && !completedTargetRef.current) return;

    const step = {
      slow: 1,
      normal: 1,
      fast: 5,
      instant: Number.MAX_SAFE_INTEGER,
    }[typingSpeed] ?? 1;

    const timer = window.setInterval(() => {
      const target = isCurrentChatStreaming
        ? liveTargetRef.current
        : completedTargetRef.current;

      const current = streamedDisplayRef.current;

      if (!target.startsWith(current)) {
        streamedDisplayRef.current = '';
        setStreamedDisplay('');
        return;
      }

      if (target.length === current.length) {
        if (!isCurrentChatStreaming) window.clearInterval(timer);
        return;
      }

      streamedDisplayRef.current = advanceTypewriter(
        current,
        target,
        step,
      );

      setStreamedDisplay(streamedDisplayRef.current);
    }, typingSpeed === 'slow' ? 100 : 40);

    return () => window.clearInterval(timer);
  }, [
    activeId,
    isCurrentChatStreaming,
    lastMessage?.id,
    typingSpeed,
  ]);

  // Autoplay: speak a reply once it is finished, never while it streams.
  const voiceOutputEnabled = useAppStore(
    (s) => s.settings.voiceOutputEnabled,
  );

  const voiceAutoplay = useAppStore(
    (s) => s.settings.voiceAutoplay,
  );

  const voiceChatActive = useTtsStore(
    (s) => s.voiceChatActive,
  );

  // Probe the backend as soon as voice output is switched on.
  useEffect(() => {
    if (!voiceOutputEnabled) return;
    useTtsStore.getState().ensureHealth();
  }, [voiceOutputEnabled]);

  // Speak on the falling edge of a stream.
  const streamingConversationRef = useRef<string | null>(null);

  useEffect(() => {
    const last = messages[messages.length - 1];
    const tts = useTtsStore.getState();

    const justFinished = shouldAutoplayFinishedReply(
      streamingConversationRef.current,
      activeId,
      streamState.isStreaming,
      last,
      tts.autoSpokenId,
    );

    streamingConversationRef.current =
      isCurrentChatStreaming ? activeId : null;

    if (!justFinished) return;
    if (voiceChatActive || !voiceOutputEnabled || !voiceAutoplay) return;

    if (!last || last.role !== 'assistant' || activeId === null) return;

    const completedConversationId = activeId;
    const completedMessageId = last.id;

    // Start browser speech immediately when the completed message is already
    // on screen. TTS health checks are still performed in the background;
    // speak() itself falls back to the server when browser speech is absent.
    const app = useAppStore.getState();
    const currentTts = useTtsStore.getState();
    const currentLast = app.messages[app.messages.length - 1];

    if (
      app.activeId !== completedConversationId ||
      app.streamState.isStreaming ||
      currentTts.voiceChatActive ||
      !app.settings.voiceOutputEnabled ||
      !app.settings.voiceAutoplay ||
      currentLast?.id !== completedMessageId ||
      currentTts.autoSpokenId === completedMessageId
    ) {
      return;
    }

    const text = stripThinkTags(currentLast.content);
    if (!text) return;

    currentTts.markAutoSpoken(completedMessageId);
    void currentTts.speak(completedMessageId, text);
  }, [
    activeId,
    messages,
    streamState.isStreaming,
    isCurrentChatStreaming,
    voiceOutputEnabled,
    voiceAutoplay,
    voiceChatActive,
  ]);

  const currentStreamContent = isCurrentChatStreaming
    ? streamState.content
    : '';

  // Check if any data sources are connected.
  const [hasConnectedSources, setHasConnectedSources] =
    useState<boolean | null>(null);

  const [bannerDismissed, setBannerDismissed] = useState(false);

  useEffect(() => {
    listConnectors()
      .then((list) =>
        setHasConnectedSources(list.some((c) => c.connected)),
      )
      .catch(() => setHasConnectedSources(null));
  }, []);

  useEffect(() => {
    // Sending a message always pins the view to the bottom.
    if (isCurrentChatStreaming && !wasStreaming.current) {
      shouldAutoScroll.current = true;
    }

    wasStreaming.current = isCurrentChatStreaming;

    if (shouldAutoScroll.current && listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [
    messages,
    currentStreamContent,
    isCurrentChatStreaming,
  ]);

  const handleScroll = () => {
    if (!listRef.current) return;

    const {
      scrollTop,
      scrollHeight,
      clientHeight,
    } = listRef.current;

    const distance = scrollHeight - scrollTop - clientHeight;
    const scrolledUp = scrollTop < lastScrollTop.current;

    lastScrollTop.current = scrollTop;

    if (scrolledUp && distance >= 1) {
      // Stop autoscroll when the user scrolls up.
      shouldAutoScroll.current = false;
    } else if (!scrolledUp) {
      // Re-engage when the user returns to the bottom.
      shouldAutoScroll.current = distance < 2;
    }
  };

  const isEmpty =
    messages.length === 0 && !isCurrentChatStreaming;

  const [githubPermissionRequests, setGitHubPermissionRequests] = useState<GitHubPermissionRequest[]>([]);
  const [githubPermissionSaving, setGitHubPermissionSaving] = useState<string | null>(null);
  const [githubPermissionNotice, setGitHubPermissionNotice] = useState('');

  useEffect(() => {
    let active = true;
    const refreshPermissionRequests = async () => {
      try {
        const response = await apiFetch('/v1/plugins/github/requests/pending');
        if (!response.ok) return;
        const data = await response.json();
        if (active) setGitHubPermissionRequests(data.requests || []);
      } catch {
        // GitHub plugin is optional; keep chat usable if it is unavailable.
      }
    };
    void refreshPermissionRequests();
    const timer = window.setInterval(() => void refreshPermissionRequests(), 1800);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  const decideGitHubPermission = async (requestId: string, decision: 'deny' | 'once' | 'always') => {
    setGitHubPermissionSaving(requestId);
    try {
      const response = await apiFetch(`/v1/plugins/github/requests/${encodeURIComponent(requestId)}/decision`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'Could not save GitHub permission');
      setGitHubPermissionRequests((current) => current.filter((item) => item.id !== requestId));
      setGitHubPermissionNotice(
        decision === 'deny'
          ? 'GitHub access denied for this request.'
          : decision === 'once'
            ? 'One-time access approved. Ask Jarvis to continue the task.'
            : 'Access remembered for this repository and permission type.',
      );
    } catch (error) {
      console.error('GitHub permission decision failed:', error);
    } finally {
      setGitHubPermissionSaving(null);
    }
  };

  return (
    <div className="flex flex-col h-full">
      {(githubPermissionNotice || githubPermissionRequests.length > 0) && (
        <div className="mx-4 mt-3 space-y-2 shrink-0" aria-live="polite">
          {githubPermissionNotice && (
            <p className="rounded-lg px-3 py-2 text-xs" style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}>{githubPermissionNotice}</p>
          )}
          {githubPermissionRequests.map((request) => (
            <section key={request.id} className="rounded-xl p-4" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>GitHub access request</h3>
                  <p className="mt-1 text-sm" style={{ color: 'var(--color-text-secondary)' }}>
                    Jarvis requests <strong>{request.scope}</strong> access to <strong>{request.repository}</strong>.
                  </p>
                  <p className="mt-1 text-xs" style={{ color: 'var(--color-text-tertiary)' }}>This permission applies only to this repository and access type.</p>
                </div>
                {githubPermissionSaving === request.id && <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>Saving…</span>}
              </div>
              <div className="mt-3 flex flex-wrap gap-2">
                <button disabled={githubPermissionSaving !== null} onClick={() => void decideGitHubPermission(request.id, 'deny')} className="rounded-lg px-3 py-2 text-xs font-medium disabled:opacity-50" style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text-secondary)' }}>Deny</button>
                <button disabled={githubPermissionSaving !== null} onClick={() => void decideGitHubPermission(request.id, 'once')} className="rounded-lg px-3 py-2 text-xs font-medium disabled:opacity-50" style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text)' }}>Use once</button>
                <button disabled={githubPermissionSaving !== null} onClick={() => void decideGitHubPermission(request.id, 'always')} className="rounded-lg px-3 py-2 text-xs font-medium disabled:opacity-50" style={{ background: 'var(--color-accent)', color: 'white' }}>Always allow</button>
              </div>
            </section>
          ))}
        </div>
      )}
      {/* Data sources banner */}
      {hasConnectedSources === false && !bannerDismissed && (
        <div
          className="mx-4 mb-2 flex items-center gap-3 px-4 py-3 rounded-lg text-sm shrink-0"
          style={{
            background: 'var(--color-accent-subtle)',
            border: '1px solid var(--color-border)',
          }}
        >
          <Database
            size={16}
            style={{
              color: 'var(--color-accent)',
              flexShrink: 0,
            }}
          />

          <span
            style={{
              color: 'var(--color-text-secondary)',
              flex: 1,
            }}
          >
            Connect your data sources (Gmail, iMessage, Slack, etc.) to get personalized answers.
          </span>

          <button
            onClick={() => navigate('/data-sources')}
            className="px-3 py-1 rounded text-xs font-medium cursor-pointer"
            style={{
              background: 'var(--color-accent)',
              color: 'var(--color-on-accent)',
              border: 'none',
            }}
          >
            Connect
          </button>

          <button
            onClick={() => setBannerDismissed(true)}
            className="p-1 rounded cursor-pointer"
            style={{
              color: 'var(--color-text-tertiary)',
              background: 'transparent',
              border: 'none',
            }}
          >
            <X size={14} />
          </button>
        </div>
      )}

      <div
        ref={listRef}
        onScroll={handleScroll}
        className="flex-1 overflow-y-auto"
      >
        {isEmpty ? (
          <div className="flex flex-col items-center justify-center h-full px-4">
            <div
              className="w-12 h-12 rounded-2xl flex items-center justify-center mb-4"
              style={{
                background: 'var(--color-accent-subtle)',
                color: 'var(--color-accent)',
              }}
            >
              <Sparkles size={24} />
            </div>

            <h2
              className="text-xl font-semibold mb-2"
              style={{ color: 'var(--color-text)' }}
            >
              {getGreeting()}
            </h2>

            <p
              className="text-sm text-center max-w-sm mb-6"
              style={{ color: 'var(--color-text-secondary)' }}
            >
              Ask anything. Your AI runs locally — private, fast, and always available.
            </p>

            {/* Quick action hints */}
            <div className="flex gap-3">
              <button
                onClick={() => navigate('/data-sources')}
                className="flex items-center gap-2 px-4 py-2.5 rounded-lg text-xs cursor-pointer transition-colors"
                style={{
                  background: 'var(--color-bg-secondary)',
                  border: '1px solid var(--color-border)',
                  color: 'var(--color-text-secondary)',
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.borderColor =
                    'var(--color-accent)';
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.borderColor =
                    'var(--color-border)';
                }}
              >
                <Database
                  size={14}
                  style={{ color: 'var(--color-accent)' }}
                />
                Connect Data Sources
              </button>

              <button
                onClick={() => {
                  navigate('/data-sources');

                  setTimeout(() => {
                    window.dispatchEvent(
                      new CustomEvent('switch-tab', {
                        detail: 'messaging',
                      }),
                    );
                  }, 100);
                }}
                className="flex items-center gap-2 px-4 py-2.5 rounded-lg text-xs cursor-pointer transition-colors"
                style={{
                  background: 'var(--color-bg-secondary)',
                  border: '1px solid var(--color-border)',
                  color: 'var(--color-text-secondary)',
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.borderColor =
                    'var(--color-accent)';
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.borderColor =
                    'var(--color-border)';
                }}
              >
                <MessageSquare
                  size={14}
                  style={{ color: 'var(--color-accent)' }}
                />
                Set Up Messaging Channels
              </button>
            </div>
          </div>
        ) : (
          <div className="max-w-[var(--chat-max-width)] mx-auto px-4 py-6">
            {messages.map((msg, i) => {
              const isLastAssistant =
                i === messages.length - 1 &&
                msg.role === 'assistant';

              const isTypewriterMessage =
                isLastAssistant &&
                (
                  isCurrentChatStreaming ||
                  (
                    streamedMessageId === msg.id &&
                    streamedConversationId.current === activeId
                  )
                );

              const displayText =
                streamedMessageIdRef.current === msg.id &&
                streamedConversationId.current === activeId
                  ? streamedDisplay
                  : '';

              const isTyping =
                isTypewriterMessage &&
                (
                  isCurrentChatStreaming ||
                  displayText !== msg.content
                );

              return (
                <MessageBubble
                  key={msg.id}
                  message={msg}
                  isLive={isTyping}
                  displayContent={
                    isTypewriterMessage
                      ? displayText
                      : undefined
                  }
                />
              );
            })}

            {(() => {
              if (
                !isCurrentChatStreaming ||
                streamState.content !== ''
              ) {
                return null;
              }

              // ResearchTimeline handles its own loading state.
              const last = messages[messages.length - 1];

              if (
                last?.role === 'assistant' &&
                last.isResearch
              ) {
                return null;
              }

              return (
                <div className="flex justify-start mb-4">
                  <StreamingDots phase={streamState.phase} />
                </div>
              );
            })()}
          </div>
        )}
      </div>

      <InputArea />
    </div>
  );
}
