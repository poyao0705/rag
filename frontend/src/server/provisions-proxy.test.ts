import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import { CitationSchema } from "#/lib/api/provisions";
import { proxyProvisionRequest } from "#/server/provisions-proxy";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("proxyProvisionRequest", () => {
  it("rejects non-numeric, zero, and int4-overflow ids with 422", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const req = new Request("http://localhost:3000/api/provisions/0");

    for (const badId of ["0", "-1", "abc", "2147483648", "12/../../chats"]) {
      const response = await proxyProvisionRequest(badId, req);
      expect(response.status).toBe(422);
    }

    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("forwards valid requests and strips hop-by-hop headers", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ eli_id: "art_6" }), {
        status: 200,
        headers: {
          "content-type": "application/json",
          "content-encoding": "gzip",
          "content-length": "999",
          "transfer-encoding": "chunked",
        },
      }),
    );

    const response = await proxyProvisionRequest(
      "313",
      new Request("http://localhost:3000/api/provisions/313"),
    );

    expect(response.status).toBe(200);
    expect(response.headers.get("content-encoding")).toBeNull();
    expect(response.headers.get("content-length")).toBeNull();
    expect(response.headers.get("transfer-encoding")).toBeNull();
    expect(await response.json()).toEqual({ eli_id: "art_6" });
  });

  it("returns 502 JSON when upstream fetch fails", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("fetch failed"));

    const response = await proxyProvisionRequest(
      "313",
      new Request("http://localhost:3000/api/provisions/313"),
    );

    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ detail: "Backend unavailable." });
  });
});

describe("CitationSchema", () => {
  it("rejects non-http(s) src_url schemes", () => {
    const base = {
      provision_id: 313,
      document_version: "consolidated",
      section_type: "article" as const,
      article_number: "6",
      title: "Classification rules",
    };

    expect(
      CitationSchema.safeParse({ ...base, src_url: "https://eur-lex.europa.eu/ai-act" }).success,
    ).toBe(true);
    expect(CitationSchema.safeParse({ ...base, src_url: "javascript:alert(1)" }).success).toBe(
      false,
    );
  });
});
