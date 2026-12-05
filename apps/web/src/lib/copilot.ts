/* The assistant's answer as it is written: POST /copilot/chat/stream answers with newline-delimited JSON events.
   Sign-in, token refresh and refusals before the stream starts (budget, rate limit, permissions) behave like any
   other request (apiFetch). */

import { ApiError, apiFetch } from "./api";

export type ChatMessage = {
  id: string;
  role: "user" | "assistant" | "tool" | "system";
  content: string;
  created_at: string;
  provider: string | null;
  model: string | null;
  is_ai: boolean | null;
  tools_used: string[] | null;
  citations: { tool: string; source: string; tool_call_id: string }[] | null;
  error: string | null;
};

export type ChatDone = { type: "done"; conversation_id: string; message: ChatMessage };
export type ChatEvent =
  | { type: "start"; conversation_id: string }
  | { type: "delta"; text: string }
  | { type: "reset" } // text from a turn that went on to look something up: discard it
  | { type: "tool"; name: string }
  | ChatDone
  | { type: "error"; message: string };

/** Split a growing text buffer into complete lines; returns the events and what is left over. */
export function parseLines(buffer: string): { events: ChatEvent[]; rest: string } {
  const events: ChatEvent[] = [];
  let rest = buffer;
  for (let i = rest.indexOf("\n"); i >= 0; i = rest.indexOf("\n")) {
    const line = rest.slice(0, i).trim();
    rest = rest.slice(i + 1);
    if (line) events.push(JSON.parse(line) as ChatEvent);
  }
  return { events, rest };
}

export async function streamChat(
  body: { message: string; conversation_id: string | null },
  onEvent: (e: ChatEvent) => void,
  signal?: AbortSignal,
): Promise<ChatDone> {
  const res = await apiFetch("/copilot/chat/stream", { method: "POST", body, signal });
  let done: ChatDone | null = null;
  const handle = (e: ChatEvent) => {
    if (e.type === "error") throw new ApiError(0, "stream_failed", e.message);
    if (e.type === "done") done = e;
    onEvent(e);
  };
  const reader = res.body?.getReader();
  if (!reader) {
    parseLines((await res.text()) + "\n").events.forEach(handle);
  } else {
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done: finished } = await reader.read();
      if (finished) break;
      const parsed = parseLines(buffer + decoder.decode(value, { stream: true }));
      buffer = parsed.rest;
      parsed.events.forEach(handle);
    }
    parseLines(buffer + decoder.decode() + "\n").events.forEach(handle);
  }
  if (!done) throw new ApiError(0, "network_error", "The connection closed before the answer was complete");
  return done;
}
