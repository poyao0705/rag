import { createFileRoute } from "@tanstack/react-router";

import { proxyProvisionRequest } from "#/server/provisions-proxy";

export const Route = createFileRoute("/api/provisions/$provisionId")({
  server: {
    handlers: {
      GET: ({ params, request }) => proxyProvisionRequest(params.provisionId, request),
    },
  },
});
