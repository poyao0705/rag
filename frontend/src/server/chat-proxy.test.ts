import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import { proxyChatRequest } from "#/server/chat-proxy";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("proxyChatRequest", () => {
  it("forwards chat POST requests and strips hop-by-hop response headers", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response("data: [DONE]\n\n", {
        status: 200,
        headers: {
          "content-type": "text/event-stream",
          "content-encoding": "gzip",
          "content-length": "15",
          "transfer-encoding": "chunked",
        },
      }),
    );

    const body = JSON.stringify({ id: "c1", messages: [] });
    const response = await proxyChatRequest(
      new Request("http://localhost:3000/api/chat", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body,
      }),
    );

    expect(fetchSpy).toHaveBeenCalledOnce();
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/event-stream");
    expect(response.headers.get("content-encoding")).toBeNull();
    expect(response.headers.get("content-length")).toBeNull();
    expect(response.headers.get("transfer-encoding")).toBeNull();
    expect(await response.text()).toBe("data: [DONE]\n\n");
  });

  it("returns 502 JSON when upstream fetch fails", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("fetch failed"));

    const response = await proxyChatRequest(
      new Request("http://localhost:3000/api/chat", {
        method: "POST",
        body: "{}",
      }),
    );

    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ detail: "Backend unavailable." });
  });
});
