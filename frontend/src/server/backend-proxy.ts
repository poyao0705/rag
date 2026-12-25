import { env } from "#/env";

const STRIPPED_RESPONSE_HEADERS = [
  "content-encoding",
  "content-length",
  "transfer-encoding",
] as const;

export async function fetchBackend(path: string, init: RequestInit): Promise<Response> {
  let upstream: Response;
  try {
    upstream = await fetch(new URL(path, env.BACKEND_URL), init);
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
