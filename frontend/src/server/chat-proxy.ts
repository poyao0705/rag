import { fetchBackend } from "#/server/backend-proxy";

export async function proxyChatRequest(request: Request): Promise<Response> {
  return fetchBackend("/api/chats", {
    method: "POST",
    headers: {
      "content-type": request.headers.get("content-type") ?? "application/json",
    },
    body: await request.text(),
    signal: request.signal,
  });
}
