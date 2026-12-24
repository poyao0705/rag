import { env } from "#/env";

const STRIPPED_RESPONSE_HEADERS = [
  "content-encoding",
  "content-length",
  "transfer-encoding",
] as const;

export async function proxyChatRequest(request: Request): Promise<Response> {
  const upstream = await fetch(new URL("/api/chats", env.BACKEND_URL), {
    method: "POST",
    headers: {
      "content-type": request.headers.get("content-type") ?? "application/json",
    },
    body: await request.text(),
    signal: request.signal,
  });

  const headers = new Headers(upstream.headers);
  for (const header of STRIPPED_RESPONSE_HEADERS) {
    headers.delete(header);
  }

  return new Response(upstream.body, {
    status: upstream.status,
    headers,
  });
}
