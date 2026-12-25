import { env } from "#/env";

const POSITIVE_INT_PATTERN = /^[1-9]\d*$/;
const MAX_PG_INT4 = 2_147_483_647;
const UPSTREAM_TIMEOUT_MS = 10_000;

const STRIPPED_RESPONSE_HEADERS = [
  "content-encoding",
  "content-length",
  "transfer-encoding",
] as const;

export async function proxyProvisionRequest(
  provisionId: string,
  request: Request,
): Promise<Response> {
  if (!POSITIVE_INT_PATTERN.test(provisionId) || Number(provisionId) > MAX_PG_INT4) {
    return Response.json({ detail: "Invalid provision_id." }, { status: 422 });
  }

  let upstream: Response;
  try {
    upstream = await fetch(new URL(`/api/provisions/${provisionId}`, env.BACKEND_URL), {
      method: "GET",
      headers: {
        accept: "application/json",
      },
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(UPSTREAM_TIMEOUT_MS)]),
    });
  } catch {
    return Response.json({ detail: "Backend unavailable." }, { status: 502 });
  }

  const headers = new Headers(upstream.headers);
  for (const header of STRIPPED_RESPONSE_HEADERS) {
    headers.delete(header);
  }

  return new Response(upstream.body, {
    status: upstream.status,
    headers,
  });
}
