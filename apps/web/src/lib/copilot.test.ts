import { afterEach, describe, expect, it, vi } from "vitest";
import { parseLines, streamChat, type ChatEvent } from "./copilot";

const done = { type: "done", conversation_id: "c1", message: { id: "m1", role: "assistant", content: "Net ₹420." } };

function streamOf(...parts: (string | Uint8Array)[]): Response {
  const enc = new TextEncoder();
  const body = new ReadableStream({
    start(c) {
      parts.forEach((p) => c.enqueue(typeof p === "string" ? enc.encode(p) : p));
      c.close();
    },
  });
  return new Response(body, { status: 200, headers: { "content-type": "application/x-ndjson" } });
}

afterEach(() => vi.unstubAllGlobals());

describe("assistant stream", () => {
  it("keeps a line that arrives in pieces until it is complete", () => {
    const a = parseLines('{"type":"delta","text":"Net "}\n{"type":"del');
    expect(a.events).toEqual([{ type: "delta", text: "Net " }]);
    const b = parseLines(a.rest + 'ta","text":"₹420."}\n');
    expect(b.events).toEqual([{ type: "delta", text: "₹420." }]);
    expect(b.rest).toBe("");
  });

  it("delivers events in order, even when chunks split lines and characters", async () => {
    const bytes = new TextEncoder().encode(JSON.stringify({ type: "delta", text: "₹420." }) + "\n");
    const cut = bytes.indexOf(0xe2) + 1; // between the bytes of the rupee sign (E2 82 B9)
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        streamOf(
          '{"type":"start","conversation_id":"c1"}\n{"type":"tool","name":"get_sales_summary"}\n',
          bytes.slice(0, cut),
          bytes.slice(cut),
          JSON.stringify(done),
        ),
      ),
    );
    const seen: ChatEvent[] = [];
    const out = await streamChat({ message: "sales?", conversation_id: null }, (e) => seen.push(e));
    expect(seen.map((e) => e.type)).toEqual(["start", "tool", "delta", "done"]);
    expect(out.message.content).toBe("Net ₹420.");
  });

  it("fails when the stream reports an error or ends without an answer", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => streamOf('{"type":"error","message":"The answer could not be completed."}\n')));
    await expect(streamChat({ message: "x", conversation_id: null }, () => undefined)).rejects.toThrow("could not be completed");
    vi.stubGlobal("fetch", vi.fn(async () => streamOf('{"type":"delta","text":"Net"}\n')));
    await expect(streamChat({ message: "x", conversation_id: null }, () => undefined)).rejects.toThrow("before the answer was complete");
  });
});
