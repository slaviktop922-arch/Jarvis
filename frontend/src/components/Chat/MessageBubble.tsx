import { useState, useMemo } from 'react';
import ReactMarkdown from 'react-markdown';
import rehypeHighlight from 'rehype-highlight';
import rehypeKatex from 'rehype-katex';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import 'katex/dist/katex.min.css';
import { Copy, Check, Pencil } from 'lucide-react';
import { AudioPlayer } from './AudioPlayer';
import { ToolCallCard } from './ToolCallCard';
import { ResearchTimeline } from './ResearchTimeline';
import { rehypeCitations } from '../../lib/rehype-citations';
import { XRayFooter } from './XRayFooter';
import { SpeakMessageButton } from './SpeakMessageButton';
import type { ChatMessage } from '../../types';
import { stripThinkTags } from '../../lib/message-text';

interface Props {
  message: ChatMessage;
  isLive?: boolean;
  displayContent?: string;
}

function getTextContent(node: any): string {
  if (typeof node === 'string' || typeof node === 'number') {
    return String(node);
  }
  if (Array.isArray(node)) {
    return node.map(getTextContent).join('');
  }
  if (node?.props?.children) {
    return getTextContent(node.props.children);
  }
  return '';
}

// Each block picks its own direction from its first strong character, so an
// Arabic paragraph next to English text renders right-to-left with its
// punctuation in place. Code blocks explicitly stay left-to-right.
const AUTO_DIR_TAGS = ['p', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'th', 'td'] as const;

const autoDirComponents = Object.fromEntries(
  AUTO_DIR_TAGS.map((Tag) => [
    Tag,
    ({ node: _node, ...props }: any) => <Tag dir="auto" {...props} />,
  ]),
);

function CodeBlockPre({ children, ...props }: any) {
  const [copied, setCopied] = useState(false);
  const codeElement = Array.isArray(children) ? children[0] : children;
  const className = codeElement?.props?.className || '';
  const match = /language-([\w-]+)/.exec(className);
  const lang = match ? match[1] : '';
  const code = getTextContent(codeElement?.props?.children).replace(/\n$/, '');

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div
      className="code-block-wrapper relative my-3"
      dir="ltr"
      style={{ borderRadius: 'var(--radius-md)', overflow: 'hidden' }}
    >
      <div
        className="flex items-center justify-between px-4 py-1.5 text-xs"
        style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text-tertiary)' }}
      >
        <span className="font-mono">{lang || 'code'}</span>
        <button
          onClick={handleCopy}
          className="flex items-center gap-1 px-2 py-0.5 rounded transition-colors cursor-pointer"
          style={{ color: 'var(--color-text-tertiary)' }}
          onMouseEnter={(e) => (e.currentTarget.style.color = 'var(--color-text-secondary)')}
          onMouseLeave={(e) => (e.currentTarget.style.color = 'var(--color-text-tertiary)')}
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre {...props} style={{ margin: 0, borderRadius: 0 }}>
        {children}
      </pre>
    </div>
  );
}

function CopyMessageButton({ content }: { content: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  return (
    <button
      onClick={handleCopy}
      className="p-1.5 rounded cursor-pointer transition-colors"
      style={{ color: copied ? 'var(--color-accent)' : 'var(--color-text-tertiary)' }}
      title={copied ? 'Copied' : 'Copy message'}
      aria-label={copied ? 'Message copied' : 'Copy message'}
    >
      {copied ? <Check size={14} /> : <Copy size={14} />}
    </button>
  );
}

function UserActions({ message }: { message: ChatMessage }) {
  const [draft, setDraft] = useState<string | null>(null);

  if (draft !== null) {
    return (
      <div className="mt-2 w-full max-w-[85%]">
        <textarea
          autoFocus
          aria-label="Edit message"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          rows={4}
          className="w-full rounded-lg p-3 text-sm outline-none"
          style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}
        />
        <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
          This message and everything after it will be replaced.
        </div>
        <div className="mt-1 flex justify-end gap-2 text-sm">
          <button type="button" className="rounded-md px-3 py-1.5 cursor-pointer" style={{ color: 'var(--color-text-secondary)' }} onClick={() => setDraft(null)}>
            Cancel
          </button>
          <button
            type="button"
            disabled={!draft.trim()}
            className="rounded-md px-3 py-1.5 cursor-pointer disabled:opacity-50"
            style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)' }}
            onClick={() => {
              window.dispatchEvent(new CustomEvent('jarvis:resend', { detail: { messageId: message.id, text: draft.trim() } }));
              setDraft(null);
            }}
          >
            Send
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="mt-1 flex gap-1">
      <CopyMessageButton content={message.content} />
      <button
        type="button"
        title="Edit message"
        aria-label="Edit message"
        onClick={() => setDraft(message.content)}
        className="p-1.5 rounded cursor-pointer"
        style={{ color: 'var(--color-text-tertiary)' }}
      >
        <Pencil size={14} />
      </button>
    </div>
  );
}

export function MessageBubble({
  message,
  isLive = false,
  displayContent,
}: Props) {
  const isUser = message.role === 'user';

  const content = displayContent ?? message.content;
  const cleanContent = useMemo(() => stripThinkTags(content), [content]);

  // Build a ref→source lookup once per render. Memoized so the rehype plugin
  // identity stays stable until the source list actually changes.
  const sourcesMap = useMemo(() => {
    const m = new Map<number, NonNullable<ChatMessage['researchSources']>[number]>();
    for (const s of message.researchSources ?? []) {
      if (typeof s.ref === 'number') m.set(s.ref, s);
    }
    return m;
  }, [message.researchSources]);

  const rehypePlugins = useMemo(() => {
    const base: any[] = [[rehypeHighlight, { detect: true }], rehypeKatex];
    if (sourcesMap.size > 0) base.push([rehypeCitations, { sources: sourcesMap }]);
    return base;
  }, [sourcesMap]);

  if (isUser) {
    return (
      <div className="flex flex-col items-end mb-4">
        <div
          dir="auto"
          className="max-w-[85%] px-4 py-2.5 text-sm leading-relaxed"
          style={{
            background: 'var(--color-user-bubble)',
            color: 'var(--color-user-bubble-text)',
            borderRadius: 'var(--radius-xl) var(--radius-xl) var(--radius-sm) var(--radius-xl)',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
          }}
        >
          {message.content}
          {message.attachments && message.attachments.length > 0 && (
            <div className="flex flex-wrap gap-2 mt-2">
              {message.attachments.map((attachment, index) => (
                <div key={`${attachment.name}-${index}`} className="flex flex-col gap-1">
                  {attachment.dataUrl ? (
                    <img
                      src={attachment.dataUrl}
                      alt={attachment.name}
                      className="max-w-56 max-h-48 rounded-lg object-contain"
                    />
                  ) : (
                    <span className="rounded-md px-2 py-1 text-xs" style={{ background: 'var(--color-bg-tertiary)' }}>
                      {attachment.name}
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
        <UserActions message={message} />
      </div>
    );
  }

  return (
    <div className="group mb-6">
      {(message.isResearch || (message.researchTraces && message.researchTraces.length > 0)) && (
        <ResearchTimeline
          traces={message.researchTraces ?? []}
          isLive={isLive}
          hasContent={cleanContent.length > 0}
        />
      )}

      {message.toolCalls && message.toolCalls.length > 0 && (
        <div className="mb-3 flex flex-col gap-2">
          {message.toolCalls.map((tc) => (
            <ToolCallCard key={tc.id} toolCall={tc} />
          ))}
        </div>
      )}

      {message.audio?.url && <AudioPlayer src={message.audio.url} />}

      {message.attachments?.filter((attachment) => attachment.dataUrl).map((attachment, index) => (
        <a
          key={`${attachment.name}-${index}`}
          href={attachment.dataUrl}
          download={attachment.name}
          className="block w-fit mb-3"
          title="Download generated image"
        >
          <img
            src={attachment.dataUrl}
            alt={attachment.name}
            className="max-w-full max-h-[512px] rounded-xl"
          />
        </a>
      ))}

      {/* Assistant content is rendered directly on the chat background, without
          an enclosing message card. Code fences keep their own copy controls. */}
      {cleanContent && (
        <div className="prose max-w-none">
          <ReactMarkdown
            remarkPlugins={[remarkGfm, remarkMath]}
            rehypePlugins={rehypePlugins}
            components={{
              ...autoDirComponents,
              pre: CodeBlockPre,
            }}
          >
            {cleanContent}
          </ReactMarkdown>
          {isLive && cleanContent.length > 0 && (
            <span
              aria-label="Response in progress"
              className="ml-1 inline-block h-[1em] w-1 animate-pulse motion-reduce:animate-none align-[-0.15em]"
              style={{ background: 'var(--color-accent)' }}
            />
          )}
        </div>
      )}

      {/* All message actions share one compact row below the answer. */}
      {!isLive && cleanContent && (
        <div className="flex items-center gap-2 mt-2">
          <CopyMessageButton content={cleanContent} />
          <SpeakMessageButton messageId={message.id} content={cleanContent} />
        </div>
      )}

      <XRayFooter
        usage={message.usage}
        telemetry={message.telemetry}
        isResearch={message.isResearch}
      />
    </div>
  );
}
