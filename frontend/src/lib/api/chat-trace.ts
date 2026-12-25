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
export type TraceStepKind = "search" | "provision" | "risk" | "tool" | "reasoning";

export interface TraceBadge {
  key: string;
  label: string;
  tone: "default" | "secondary" | "destructive";
}

export type TraceStepDetail =
  | { kind: "error"; message: string }
  | { kind: "badges"; badges: readonly [TraceBadge, ...TraceBadge[]] }
  | { kind: "text"; text: string }
  | { kind: "reasoning"; text: string };

export interface TraceStep {
  id: string;
  kind: TraceStepKind;
  status: TraceStepStatus;
  title: string;
  description?: string;
  detail?: TraceStepDetail;
}

const SearchInputSchema = z.object({
  query: z.string(),
});

const RetrievedChunkSchema = z.object({
  citation: CitationSchema,
});

const SearchOutputSchema = z.union([
  z.array(RetrievedChunkSchema),
  z.object({ result: z.array(RetrievedChunkSchema) }).transform((value) => value.result),
]);

const GetProvisionInputSchema = z.object({
  section_type: z.enum(["article", "annex", "recital"]),
  number: z.union([z.string(), z.number()]),
});

const ProvisionOutputSchema = z.object({
  citation: CitationSchema,
});

const RiskOutputSchema = z.object({
  category: z.enum(["prohibited", "high_risk", "limited_risk", "minimal_risk"]),
  confidence: z.number(),
  citations: z.array(CitationSchema),
});

const RISK_LABELS: Record<z.infer<typeof RiskOutputSchema>["category"], string> = {
  prohibited: "Prohibited",
  high_risk: "High risk",
  limited_risk: "Limited risk",
  minimal_risk: "Minimal risk",
};

function parsePayload(raw: unknown): unknown {
  if (typeof raw !== "string") {
    return raw;
  }
  try {
    return JSON.parse(raw);
  } catch {
    return raw;
  }
}

function formatProvisionTarget(input: z.infer<typeof GetProvisionInputSchema>): string {
  const kind =
    input.section_type === "article"
      ? "Article"
      : input.section_type === "annex"
        ? "Annex"
        : "Recital";
  return `${kind} ${String(input.number)}`;
}

function dedupeCitations(citations: Citation[]): Citation[] {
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

function toCitationBadges(citations: Citation[]): TraceBadge[] {
  return dedupeCitations(citations).map((citation) => ({
    key: `citation-${citation.provision_id}`,
    label: `${formatCitationLabel(citation)} (${citation.document_version})`,
    tone: "secondary",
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

function mapToolPart(part: AnyToolPart, streaming: boolean): TraceStep {
  const toolName = getToolOrDynamicToolName(part);
  const status = getToolStatus(part, streaming);
  const errorDetail: TraceStepDetail | undefined =
    part.state === "output-error" ? { kind: "error", message: part.errorText } : undefined;

  if (toolName === "search_ai_act") {
    const input = SearchInputSchema.safeParse(part.input);
    const querySuffix = input.success ? ` for "${input.data.query}"` : "";
    const verb =
      status === "running" ? "Searching" : status === "error" ? "Failed to search" : "Searched";
    const parsedOutput =
      part.state === "output-available"
        ? SearchOutputSchema.safeParse(parsePayload(part.output))
        : null;
    const citationBadges = parsedOutput?.success
      ? toCitationBadges(parsedOutput.data.map((chunk) => chunk.citation))
      : [];

    return buildStep(
      {
        id: part.toolCallId,
        kind: "search",
        status,
        title: `${verb} EU AI Act${querySuffix}`,
      },
      citationBadges.length > 0
        ? `${citationBadges.length} ${citationBadges.length === 1 ? "source" : "sources"}`
        : undefined,
      errorDetail ?? toBadgesDetail(citationBadges),
    );
  }

  if (toolName === "get_provision") {
    const input = GetProvisionInputSchema.safeParse(part.input);
    const target = input.success ? formatProvisionTarget(input.data) : "provision";
    const verb = status === "running" ? "Reading" : status === "error" ? "Failed to read" : "Read";
    const parsedOutput =
      part.state === "output-available"
        ? ProvisionOutputSchema.safeParse(parsePayload(part.output))
        : null;
    const citation = parsedOutput?.success ? parsedOutput.data.citation : null;

    return buildStep(
      {
        id: part.toolCallId,
        kind: "provision",
        status,
        title: citation ? `${verb} ${formatCitationLabel(citation)}` : `${verb} ${target}`,
      },
      citation ? citation.document_version : undefined,
      errorDetail ?? (citation ? { kind: "text", text: citation.title } : undefined),
    );
  }

  if (toolName === "classify_ai_risk") {
    const verb =
      status === "running"
        ? "Classifying"
        : status === "error"
          ? "Failed to classify"
          : "Classified";
    const parsedOutput =
      part.state === "output-available"
        ? RiskOutputSchema.safeParse(parsePayload(part.output))
        : null;
    const risk = parsedOutput?.success ? parsedOutput.data : null;
    const riskPercent = risk ? Math.round(risk.confidence * 100) : null;
    const riskDetail = risk
      ? toBadgesDetail([
          {
            key: "risk-category",
            label: `${RISK_LABELS[risk.category]} (${riskPercent}%)`,
            tone: risk.category === "prohibited" ? "destructive" : "default",
          },
          ...toCitationBadges(risk.citations),
        ])
      : undefined;

    return buildStep(
      {
        id: part.toolCallId,
        kind: "risk",
        status,
        title: `${verb} AI risk`,
      },
      risk ? `${RISK_LABELS[risk.category]} · ${riskPercent}%` : undefined,
      errorDetail ?? riskDetail,
    );
  }

  const verb = status === "running" ? "Running" : status === "error" ? "Failed to run" : "Ran";
  return buildStep(
    {
      id: part.toolCallId,
      kind: "tool",
      status,
      title: `${verb} ${toolName}`,
    },
    undefined,
    errorDetail,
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
  const steps: TraceStep[] = [];
  for (const [index, part] of message.parts.entries()) {
    if (isToolUIPart(part)) {
      steps.push(mapToolPart(part, isStreaming));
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
      if (!isToolUIPart(part) || part.state !== "output-available") {
        continue;
      }
      const payload = parsePayload(part.output);
      const toolName = getToolOrDynamicToolName(part);
      if (toolName === "search_ai_act") {
        const parsed = SearchOutputSchema.safeParse(payload);
        if (parsed.success) {
          for (const chunk of parsed.data) {
            ids.add(chunk.citation.provision_id);
          }
        }
      } else if (toolName === "get_provision") {
        const parsed = ProvisionOutputSchema.safeParse(payload);
        if (parsed.success) {
          ids.add(parsed.data.citation.provision_id);
        }
      } else if (toolName === "classify_ai_risk") {
        const parsed = RiskOutputSchema.safeParse(payload);
        if (parsed.success) {
          for (const citation of parsed.data.citations) {
            ids.add(citation.provision_id);
          }
        }
      }
    }
  }
  return ids;
}
