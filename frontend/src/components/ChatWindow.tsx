/**
 * ChatWindow — the sole UI component for the Déjà Vu demo client.
 *
 * Renders a scrollable message list and a send-input bar. On submit it
 * calls the API client, streams tokens into the assistant bubble as they
 * arrive, and displays a HIT / MISS badge per response sourced from the
 * X-Cache header. Contains zero caching logic.
 */

import { useEffect, useRef, useState } from "react";

// ── Types ─────────────────────────────────────────────────────────────

/** A message as stored in the conversation array. */
interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  /** Undefined while the message is still streaming; set on completion. */
  xCache: "HIT" | "MISS" | null | undefined;
  isStreaming: boolean;
  error: string | null;
}

// ── Sub-components ────────────────────────────────────────────────────

interface CacheBadgeProps {
  xCache: "HIT" | "MISS" | null | undefined;
}

/** Small inline badge showing HIT (green) or MISS (amber) once known. */
function CacheBadge({ xCache }: CacheBadgeProps): JSX.Element | null {
  if (xCache === undefined || xCache === null) return null;
  return (
    <span
      className={[
        "ml-2 inline-block rounded px-1.5 py-0.5 text-xs font-semibold",
        xCache === "HIT"
          ? "bg-green-100 text-green-700"
          : "bg-amber-100 text-amber-700",
      ].join(" ")}
      aria-label={`Cache ${xCache}`}
    >
      {xCache === "HIT" ? "⚡ Cache Hit" : "🔄 Cache Miss"}
    </span>
  );
}

interface MessageBubbleProps {
  message: Message;
}

/** A single chat bubble — user (right) or assistant (left). */
function MessageBubble({ message }: MessageBubbleProps): JSX.Element {
  const isUser = message.role === "user";

  return (
    <div
      className={[
        "flex w-full",
        isUser ? "justify-end" : "justify-start",
      ].join(" ")}
    >
      <div
        className={[
          "max-w-[75%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed shadow-sm",
          isUser
            ? "rounded-br-sm bg-indigo-600 text-white"
            : "rounded-bl-sm bg-white text-gray-800 ring-1 ring-gray-200",
        ].join(" ")}
      >
        {message.error !== null ? (
          <span className="text-red-500">{message.error}</span>
        ) : (
          <>
            <span className="whitespace-pre-wrap break-words">
              {message.content}
              {message.isStreaming && (
                <span
                  className="ml-0.5 inline-block h-3.5 w-0.5 animate-pulse bg-current"
                  aria-hidden="true"
                />
              )}
            </span>
            {!isUser && (
              <div className="mt-1 flex items-center">
                <CacheBadge xCache={message.xCache} />
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

// ── Main component ────────────────────────────────────────────────────

export interface ChatWindowProps {
  messages: Message[];
  onSend: (text: string) => void;
  isLoading: boolean;
}

/**
 * ChatWindow renders the full chat interface.
 * State is owned by the parent (App); this component receives messages
 * and an onSend callback as props.
 */
export function ChatWindow({
  messages,
  onSend,
  isLoading,
}: ChatWindowProps): JSX.Element {
  const [input, setInput] = useState<string>("");
  const bottomRef = useRef<HTMLDivElement>(null);

  // Scroll to the latest message whenever the list changes.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  function handleSubmit(e: React.FormEvent<HTMLFormElement>): void {
    e.preventDefault();
    const text = input.trim();
    if (!text || isLoading) return;
    setInput("");
    onSend(text);
  }

  return (
    <div className="flex h-full flex-col">
      {/* Message list */}
      <div className="flex-1 overflow-y-auto px-4 py-4">
        {messages.length === 0 && (
          <p className="mt-16 text-center text-sm text-gray-400">
            Send a message to start. Repeat a prompt to see a cache hit.
          </p>
        )}
        <div className="space-y-3">
          {messages.map((msg) => (
            <MessageBubble key={msg.id} message={msg} />
          ))}
        </div>
        <div ref={bottomRef} />
      </div>

      {/* Input bar */}
      <form
        onSubmit={handleSubmit}
        className="flex gap-2 border-t border-gray-200 bg-white px-4 py-3"
      >
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={isLoading}
          placeholder="Type a message…"
          aria-label="Message input"
          className="flex-1 rounded-xl border border-gray-300 bg-gray-50 px-4 py-2 text-sm text-gray-900 placeholder-gray-400 outline-none transition focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100 disabled:opacity-50"
        />
        <button
          type="submit"
          disabled={isLoading || input.trim().length === 0}
          aria-label="Send message"
          className="rounded-xl bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-sm transition hover:bg-indigo-700 active:scale-95 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {isLoading ? "…" : "Send"}
        </button>
      </form>
    </div>
  );
}

// Export the Message type so App.tsx can reference it.
export type { Message };
