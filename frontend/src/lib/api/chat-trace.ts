import {
  getToolOrDynamicToolName,
  isReasoningUIPart,
  isToolUIPart,
  type DynamicToolUIPart,
  type ReasoningUIPart,
  type ToolUIPart,
  type UIMessage,
} from "ai";
import { z } from "zod";

import { CitationSchema, formatCitationLabel, type Citation } from "#/lib/api/provisions";

type AnyToolPart = ToolUIPart | DynamicToolUIPart;

export type TraceStepStatus = "running" | "error" | "complete";
export type TraceStepKind = "tool" | "reasoning";

export interface TraceBadge {
  key: string;
  label: string;
}

export type TraceStepDetail =
  | { kind: "error"; message: string }
  | { kind: "badges"; badges: readonly [TraceBadge, ...TraceBadge[]] }
  | { kind: "reasoning"; text: string };

export interface TraceStep {
  id: string;
  kind: TraceStepKind;
  status: TraceStepStatus;
  title: string;
  description?: string;
  detail?: TraceStepDetail;
}

const CitationsDataPartSchema = z.object({
  type: z.literal("data-citations"),
  id: z.string().min(1).optional(),
  data: z.array(CitationSchema),
});

function dedupeCitations(citations: readonly Citation[]): Citation[] {
  const seen = new Set<number>();
  const unique: Citation[] = [];
  for (const citation of citations) {
    if (!seen.has(citation.provision_id)) {
      seen.add(citation.provision_id);
      unique.push(citation);
    }
  }
  return unique;
}

function toCitationBadges(citations: readonly Citation[]): TraceBadge[] {
  return dedupeCitations(citations).map((citation) => ({
    key: `citation-${citation.provision_id}`,
    label: `${formatCitationLabel(citation)} (${citation.document_version})`,
  }));
}

function toBadgesDetail(badges: TraceBadge[]): TraceStepDetail | undefined {
  const [first, ...rest] = badges;
  if (!first) {
    return undefined;
  }
  return { kind: "badges", badges: [first, ...rest] };
}

function getToolStatus(part: AnyToolPart, streaming: boolean): TraceStepStatus {
  if (part.state === "output-available") {
    return "complete";
  }
  if (part.state === "output-error" || part.state === "output-denied" || !streaming) {
    return "error";
  }
  return "running";
}

function indexCitationsByToolCallId(
  parts: readonly UIMessage["parts"][number][],
): Map<string, Citation[]> {
  const byId = new Map<string, Citation[]>();
  for (const part of parts) {
    if (part.type !== "data-citations") {
      continue;
    }
    const parsed = CitationsDataPartSchema.safeParse(part);
    if (!parsed.success || parsed.data.id === undefined) {
      continue;
    }
    const existing = byId.get(parsed.data.id);
    if (existing) {
      existing.push(...parsed.data.data);
    } else {
      byId.set(parsed.data.id, [...parsed.data.data]);
    }
  }
  return byId;
}

function buildStep(
  base: Pick<TraceStep, "id" | "kind" | "status" | "title">,
  description: string | undefined,
  detail: TraceStepDetail | undefined,
): TraceStep {
  return {
    ...base,
    ...(description !== undefined ? { description } : {}),
    ...(detail !== undefined ? { detail } : {}),
  };
}

function mapToolPart(
  part: AnyToolPart,
  streaming: boolean,
  citations: readonly Citation[],
): TraceStep {
  const toolName = getToolOrDynamicToolName(part);
  const status = getToolStatus(part, streaming);
  const verb = status === "running" ? "Running" : status === "error" ? "Failed to run" : "Ran";
  const badges = toCitationBadges(citations);
  const errorDetail: TraceStepDetail | undefined =
    part.state === "output-error" ? { kind: "error", message: part.errorText } : undefined;

  return buildStep(
    {
      id: part.toolCallId,
      kind: "tool",
      status,
      title: `${verb} ${toolName}`,
    },
    badges.length > 0
      ? `${badges.length} ${badges.length === 1 ? "source" : "sources"}`
      : undefined,
    errorDetail ?? toBadgesDetail(badges),
  );
}

function mapReasoningPart(part: ReasoningUIPart, index: number, streaming: boolean): TraceStep {
  const running = streaming && part.state === "streaming";
  return buildStep(
    {
      id: `reasoning-${index}`,
      kind: "reasoning",
      status: running ? "running" : "complete",
      title: running ? "Thinking" : "Thought",
    },
    undefined,
    part.text.length > 0 ? { kind: "reasoning", text: part.text } : undefined,
  );
}

export function extractTraceSteps(message: UIMessage, isStreaming: boolean): TraceStep[] {
  const citationsByToolCallId = indexCitationsByToolCallId(message.parts);
  const steps: TraceStep[] = [];
  for (const [index, part] of message.parts.entries()) {
    if (isToolUIPart(part)) {
      steps.push(mapToolPart(part, isStreaming, citationsByToolCallId.get(part.toolCallId) ?? []));
    } else if (isReasoningUIPart(part)) {
      steps.push(mapReasoningPart(part, index, isStreaming));
    }
  }
  return steps;
}

export function getMessageText(message: UIMessage): string {
  let startIndex = 0;
  for (let i = message.parts.length - 1; i >= 0; i -= 1) {
    if (message.parts[i]?.type === "data-model-response-rejected") {
      startIndex = i + 1;
      break;
    }
  }
  return message.parts
    .slice(startIndex)
    .filter((part): part is Extract<typeof part, { type: "text" }> => part.type === "text")
    .map((part) => part.text)
    .join("");
}

export function extractRetrievedProvisionIds(messages: readonly UIMessage[]): ReadonlySet<number> {
  const ids = new Set<number>();
  for (const message of messages) {
    for (const part of message.parts) {
      if (part.type !== "data-citations") {
        continue;
      }
      const parsed = CitationsDataPartSchema.safeParse(part);
      if (!parsed.success) {
        continue;
      }
      for (const citation of parsed.data.data) {
        ids.add(citation.provision_id);
      }
    }
  }
  return ids;
}
