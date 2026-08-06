/**
 * API client for POST /v1/chat/completions.
 *
 * Sends a streaming chat request to the Déjà Vu proxy and yields decoded
 * text tokens as they arrive over the SSE stream. The X-Cache response
 * header value is returned alongside the async generator so the caller
 * can display a HIT/MISS badge without any knowledge of caching internals.
 *
 * SSE format emitted by the backend:
 *   data: {raw text chunk}\n\n
 *   data: [DONE]\n\n        ← terminal sentinel
 *
 * The client strips the "data: " prefix, accumulates lines, and yields
 * each non-[DONE] chunk as a string token.
 */

const API_BASE = "/v1"; // resolved via Vite dev-server proxy in development

/** Role values matching the backend's ChatMessage schema. */
export type MessageRole = "system" | "user" | "assistant";

/** Single message in a conversation, matching ChatMessage on the backend. */
export interface ChatMessage {
  role: MessageRole;
  content: string;
}

/** Return value of sendChatMessage(). */
export interface StreamResult {
  /** Async generator that yields text tokens as they stream from the server. */
  tokens: AsyncGenerator<string, void, unknown>;
  /**
   * Value of the X-Cache response header: "HIT", "MISS", or null if absent.
   * Available immediately after the fetch response headers arrive — before
   * the stream body is consumed.
   */
  xCache: "HIT" | "MISS" | null;
}

/**
 * Post a conversation to the proxy and return a StreamResult.
 *
 * Throws if the HTTP response status is not 2xx (including 502 from a
 * provider error). The caller is responsible for catching and displaying
 * the error.
 */
export async function sendChatMessage(
  messages: ChatMessage[]
): Promise<StreamResult> {
  const response = await fetch(`${API_BASE}/chat/completions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      model: "llama3-8b-8192",
      messages,
      temperature: 0.7,
      max_tokens: 512,
      stream: true,
    }),
  });

  if (!response.ok) {
    const body = await response.text();
    throw new Error(`Request failed ${response.status}: ${body}`);
  }

  // Read X-Cache before touching the body — headers are available immediately.
  const rawXCache = response.headers.get("x-cache");
  const xCache: "HIT" | "MISS" | null =
    rawXCache === "HIT" || rawXCache === "MISS" ? rawXCache : null;

  if (response.body === null) {
    throw new Error("Response body is null — streaming not supported.");
  }

  return { tokens: _readSseStream(response.body), xCache };
}

/**
 * Consume a ReadableStream carrying SSE-formatted lines and yield each
 * non-sentinel text chunk.
 *
 * Lines that start with "data: " are stripped of their prefix.
 * The terminal "data: [DONE]" line closes the generator.
 * Empty lines (SSE field separators) are silently skipped.
 */
async function* _readSseStream(
  body: ReadableStream<Uint8Array>
): AsyncGenerator<string, void, unknown> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      // SSE events are separated by double newlines. Split on \n\n but keep
      // partial events in the buffer until a full event arrives.
      const parts = buffer.split("\n\n");
      // The last element may be an incomplete event — hold it.
      buffer = parts.pop() ?? "";

      for (const part of parts) {
        // Each part is one SSE event, potentially spanning multiple lines.
        // Extract only "data:" lines (ignore "event:", "id:", "retry:" etc.).
        for (const line of part.split("\n")) {
          const trimmed = line.trimEnd();
          if (!trimmed.startsWith("data:")) continue;

          const payload = trimmed.slice("data:".length).trimStart();

          if (payload === "[DONE]") return; // backend sentinel — stream ended
          if (payload.length > 0) yield payload;
        }
      }
    }

    // Flush any remaining buffer content after the stream closes.
    if (buffer.trim().length > 0) {
      for (const line of buffer.split("\n")) {
        const trimmed = line.trimEnd();
        if (!trimmed.startsWith("data:")) continue;
        const payload = trimmed.slice("data:".length).trimStart();
        if (payload !== "[DONE]" && payload.length > 0) yield payload;
      }
    }
  } finally {
    reader.releaseLock();
  }
}
