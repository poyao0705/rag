import { fetchBackend } from "#/server/backend-proxy";

const POSITIVE_INT_PATTERN = /^[1-9]\d*$/;
const MAX_PG_INT4 = 2_147_483_647;
const UPSTREAM_TIMEOUT_MS = 10_000;

export async function proxyProvisionRequest(
  provisionId: string,
  request: Request,
): Promise<Response> {
  if (!POSITIVE_INT_PATTERN.test(provisionId) || Number(provisionId) > MAX_PG_INT4) {
    return Response.json({ detail: "Invalid provision_id." }, { status: 422 });
  }

  return fetchBackend(`/api/provisions/${provisionId}`, {
    method: "GET",
    headers: {
      accept: "application/json",
    },
    signal: AbortSignal.any([request.signal, AbortSignal.timeout(UPSTREAM_TIMEOUT_MS)]),
  });
}
