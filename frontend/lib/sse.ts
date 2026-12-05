/**
 * Header-Safe Typed SSE Stream Consumer via fetch() (GET and POST).
 * Never uses browser EventSource so JWTs & BYOK keys never leak into query strings!
 * Properly flushes trailing decoder bytes & buffered frames on EOF.
 */

export interface SseFrame {
  event: string;
  data: Record<string, unknown>;
}

function dispatchRawFrame(rawFrame: string, onFrame: (frame: SseFrame) => void): void {
  const trimmed = rawFrame.trim();
  if (!trimmed) return;
  const lines = trimmed.split("\n");
  let eventName = "message";
  const dataLines: string[] = [];
  for (const line of lines) {
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      const val = line.slice(5);
      dataLines.push(val.startsWith(" ") ? val.slice(1) : val);
    }
  }
  if (dataLines.length > 0) {
    const joined = dataLines.join("\n").trim();
    try {
      const parsed = JSON.parse(joined) as Record<string, unknown>;
      onFrame({ event: eventName, data: parsed });
    } catch {
      onFrame({ event: eventName, data: { raw: joined } });
    }
  }
}

export async function consumeSseStream(
  url: string,
  onFrame: (frame: SseFrame) => void,
  options?: {
    method?: "GET" | "POST";
    body?: Record<string, unknown>;
    headers?: Record<string, string>;
    signal?: AbortSignal;
  }
): Promise<void> {
  const method = options?.method ?? "GET";
  const headers: Record<string, string> = {
    Accept: "text/event-stream",
    ...(options?.headers ?? {}),
  };
  if (options?.body) {
    headers["Content-Type"] = "application/json";
  }

  const response = await fetch(url, {
    method,
    headers,
    body: options?.body ? JSON.stringify(options.body) : undefined,
    signal: options?.signal,
  });

  if (!response.ok) {
    const errText = await response.text().catch(() => "");
    throw new Error(`HTTP ${response.status}: ${errText || response.statusText}`);
  }
  if (!response.body) {
    throw new Error("ReadableStream not supported by this browser.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode().replace(/\r\n/g, "\n");
        break;
      }
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      const rawFrames = buffer.split("\n\n");
      buffer = rawFrames.pop() ?? "";
      for (const rawFrame of rawFrames) {
        dispatchRawFrame(rawFrame, onFrame);
      }
    }

    // Flush any remaining trailing frames when stream closes without final \n\n
    for (const trailing of buffer.split("\n\n")) {
      dispatchRawFrame(trailing, onFrame);
    }
  } finally {
    reader.releaseLock();
  }
}
