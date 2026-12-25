import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import { fetchBackend } from "#/server/backend-proxy";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("fetchBackend", () => {
  it("forwards requests to BACKEND_URL and strips hop-by-hop response headers", async () => {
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

    const response = await fetchBackend("/api/chats", { method: "POST", body: "{}" });

    expect(fetchSpy).toHaveBeenCalledOnce();
    const target = fetchSpy.mock.calls[0]?.[0];
    expect(target instanceof URL ? target.pathname : null).toBe("/api/chats");
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/event-stream");
    expect(response.headers.get("content-encoding")).toBeNull();
    expect(response.headers.get("content-length")).toBeNull();
    expect(response.headers.get("transfer-encoding")).toBeNull();
    expect(await response.text()).toBe("data: [DONE]\n\n");
  });

  it("returns 502 JSON when upstream fetch fails", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("fetch failed"));

    const response = await fetchBackend("/api/provisions/313", { method: "GET" });

    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ detail: "Backend unavailable." });
  });
});
