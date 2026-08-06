/**
 * App — root component and sole owner of conversation state.
 *
 * Holds the messages array in useState, drives the send flow (appending
 * a user bubble, creating a streaming assistant bubble, updating it token
 * by token), and passes everything down to ChatWindow as props. No caching
 * logic lives here.
 */

import { useCallback, useState } from "react";
import { ChatWindow } from "./components/ChatWindow";
import { sendChatMessage } from "./api/client";
import type { ChatMessage } from "./api/client";
import type { Message } from "./components/ChatWindow";

function makeId(): string {
  return Math.random().toString(36).slice(2, 10);
}

export default function App(): JSX.Element {
  const [messages, setMessages] = useState<Message[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(false);

  const handleSend = useCallback(
    async (text: string): Promise<void> => {
      // 1. Append the user's message.
      const userMsg: Message = {
        id: makeId(),
        role: "user",
        content: text,
        xCache: undefined,
        isStreaming: false,
        error: null,
      };

      // 2. Append a blank streaming assistant bubble.
      const assistantId = makeId();
      const assistantMsg: Message = {
        id: assistantId,
        role: "assistant",
        content: "",
        xCache: undefined,
        isStreaming: true,
        error: null,
      };

      setMessages((prev) => [...prev, userMsg, assistantMsg]);
      setIsLoading(true);

      // Build the full conversation history to send (exclude the blank assistant stub).
      const history: ChatMessage[] = [...messages, userMsg].map((m) => ({
        role: m.role === "user" ? "user" : "assistant",
        content: m.content,
      }));

      try {
        const { tokens, xCache } = await sendChatMessage(history);

        // 3. Set xCache on the assistant bubble as soon as headers arrive.
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId ? { ...m, xCache } : m
          )
        );

        // 4. Append each token to the assistant bubble.
        for await (const token of tokens) {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantId
                ? { ...m, content: m.content + token }
                : m
            )
          );
        }

        // 5. Mark streaming complete.
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId ? { ...m, isStreaming: false } : m
          )
        );
      } catch (err) {
        const errMsg =
          err instanceof Error ? err.message : "An unexpected error occurred.";
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId
              ? { ...m, content: "", isStreaming: false, error: errMsg }
              : m
          )
        );
      } finally {
        setIsLoading(false);
      }
    },
    [messages]
  );

  return (
    <div className="flex h-screen flex-col bg-gray-100">
      {/* Header */}
      <header className="flex items-center gap-3 border-b border-gray-200 bg-white px-6 py-3 shadow-sm">
        <span className="text-2xl" aria-hidden="true">
          ♻️
        </span>
        <div>
          <h1 className="text-base font-bold text-gray-900">Déjà Vu</h1>
          <p className="text-xs text-gray-500">Semantic Cache Demo</p>
        </div>
      </header>

      {/* Chat area */}
      <main className="flex flex-1 overflow-hidden">
        <div className="mx-auto flex w-full max-w-2xl flex-col overflow-hidden">
          <ChatWindow
            messages={messages}
            onSend={(text) => void handleSend(text)}
            isLoading={isLoading}
          />
        </div>
      </main>
    </div>
  );
}
