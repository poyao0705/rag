import { createFileRoute } from "@tanstack/react-router";

import { proxyChatRequest } from "#/server/chat-proxy";

export const Route = createFileRoute("/api/chat")({
  server: {
    handlers: {
      POST: ({ request }) => proxyChatRequest(request),
    },
  },
});
