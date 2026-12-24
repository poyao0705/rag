import {
  getToolOrDynamicToolName,
  isReasoningUIPart,
  isToolUIPart,
  type DynamicToolUIPart,
  type ReasoningUIPart,
  type ToolUIPart,
  type UIMessage,
} from "ai";
import {
  BookOpenIcon,
  CircleAlertIcon,
  CircleCheckIcon,
  LoaderCircleIcon,
  ScaleIcon,
  SearchIcon,
  WrenchIcon,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { z } from "zod";

import { Badge } from "#/components/ui/badge";
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceDescription,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "#/components/ui/trace";

type AnyToolPart = ToolUIPart | DynamicToolUIPart;
export type TraceStepPart = AnyToolPart | ReasoningUIPart;

const CitationSchema = z.object({
  provision_id: z.number(),
  document_version: z.string(),
  section_type: z.enum(["article", "annex", "recital"]),
  article_number: z.string().nullable().optional(),
  annex_number: z.string().nullable().optional(),
  recital_number: z.number().nullable().optional(),
  title: z.string(),
  src_url: z.string(),
});

type CitationData = z.infer<typeof CitationSchema>;

const SearchInputSchema = z.object({
  query: z.string(),
  document_version: z.string().nullable().optional(),
  section_type: z.string().nullable().optional(),
  chapter_number: z.string().nullable().optional(),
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
  document_version: z.string().nullable().optional(),
});

const ProvisionOutputSchema = z.object({
  eli_id: z.string(),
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

function formatCitationLabel(citation: CitationData): string {
  if (citation.section_type === "article" && citation.article_number) {
    return `Article ${citation.article_number}`;
  }
  if (citation.section_type === "annex" && citation.annex_number) {
    return `Annex ${citation.annex_number}`;
  }
  if (
    citation.section_type === "recital" &&
    citation.recital_number !== null &&
    citation.recital_number !== undefined
  ) {
    return `Recital ${citation.recital_number}`;
  }
  return citation.title;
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

function dedupeCitations(citations: CitationData[]): CitationData[] {
  const seen = new Set<number>();
  const unique: CitationData[] = [];
  for (const citation of citations) {
    if (!seen.has(citation.provision_id)) {
      seen.add(citation.provision_id);
      unique.push(citation);
    }
  }
  return unique;
}

function getToolStatus(part: AnyToolPart, streaming: boolean): "running" | "error" | undefined {
  if (part.state === "output-available") {
    return undefined;
  }
  if (part.state === "output-error" || part.state === "output-denied" || !streaming) {
    return "error";
  }
  return "running";
}

function StatusIcon({
  status,
  fallback,
}: {
  status: "running" | "error" | undefined;
  fallback?: ReactNode;
}) {
  if (status === "running") {
    return <LoaderCircleIcon className="animate-spin" />;
  }
  if (status === "error") {
    return <CircleAlertIcon />;
  }
  return fallback ?? <CircleCheckIcon />;
}

function StepItem({
  title,
  description,
  status,
  icon,
  children,
}: {
  title: string;
  description?: string | undefined;
  status: "running" | "error" | undefined;
  icon?: ReactNode;
  children?: ReactNode;
}) {
  const line = (
    <TraceLine status={status}>
      <TraceIcon>
        <StatusIcon status={status} fallback={icon} />
      </TraceIcon>
      <TraceTitle>{title}</TraceTitle>
      {description ? <TraceDescription>{description}</TraceDescription> : null}
    </TraceLine>
  );

  if (!children) {
    return line;
  }

  return (
    <TraceCollapsible>
      <TraceCollapsibleTrigger>{line}</TraceCollapsibleTrigger>
      <TraceCollapsibleContent>{children}</TraceCollapsibleContent>
    </TraceCollapsible>
  );
}

function CitationBadges({ citations }: { citations: CitationData[] }) {
  if (citations.length === 0) {
    return null;
  }

  return (
    <div className="flex flex-wrap gap-1.5">
      {citations.map((citation) => (
        <Badge key={citation.provision_id} variant="secondary">
          {formatCitationLabel(citation)} ({citation.document_version})
        </Badge>
      ))}
    </div>
  );
}

function ToolStepRow({ part, streaming }: { part: AnyToolPart; streaming: boolean }) {
  const toolName = getToolOrDynamicToolName(part);
  const status = getToolStatus(part, streaming);
  const errorContent =
    part.state === "output-error" ? (
      <p className="m-0 text-xs text-destructive">{part.errorText}</p>
    ) : null;

  if (toolName === "search_ai_act") {
    const input = SearchInputSchema.safeParse(part.input);
    const querySuffix = input.success ? ` for "${input.data.query}"` : "";
    const verb =
      status === "running" ? "Searching" : status === "error" ? "Failed to search" : "Searched";
    const parsedOutput =
      part.state === "output-available"
        ? SearchOutputSchema.safeParse(parsePayload(part.output))
        : null;
    const citations = parsedOutput?.success
      ? dedupeCitations(parsedOutput.data.map((chunk) => chunk.citation))
      : [];

    return (
      <StepItem
        status={status}
        icon={<SearchIcon />}
        title={`${verb} EU AI Act${querySuffix}`}
        description={
          citations.length > 0
            ? `${citations.length} ${citations.length === 1 ? "source" : "sources"}`
            : undefined
        }
      >
        {errorContent ?? (citations.length > 0 ? <CitationBadges citations={citations} /> : null)}
      </StepItem>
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

    return (
      <StepItem
        status={status}
        icon={<BookOpenIcon />}
        title={citation ? `${verb} ${formatCitationLabel(citation)}` : `${verb} ${target}`}
        description={citation ? citation.document_version : undefined}
      >
        {errorContent ??
          (citation ? <p className="m-0 text-xs text-muted-foreground">{citation.title}</p> : null)}
      </StepItem>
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

    return (
      <StepItem
        status={status}
        icon={<ScaleIcon />}
        title={`${verb} AI risk`}
        description={
          risk ? `${RISK_LABELS[risk.category]} · ${Math.round(risk.confidence * 100)}%` : undefined
        }
      >
        {errorContent ??
          (risk ? (
            <div className="flex flex-wrap gap-1.5">
              <Badge variant={risk.category === "prohibited" ? "destructive" : "default"}>
                {RISK_LABELS[risk.category]} ({Math.round(risk.confidence * 100)}%)
              </Badge>
              <CitationBadges citations={dedupeCitations(risk.citations)} />
            </div>
          ) : null)}
      </StepItem>
    );
  }

  const verb = status === "running" ? "Running" : status === "error" ? "Failed to run" : "Ran";
  return (
    <StepItem status={status} icon={<WrenchIcon />} title={`${verb} ${toolName}`}>
      {errorContent}
    </StepItem>
  );
}

function ReasoningStepRow({ part, streaming }: { part: ReasoningUIPart; streaming: boolean }) {
  const running = streaming && part.state === "streaming";
  const line = (
    <TraceLine status={running ? "running" : undefined}>
      <TraceIcon>
        <StatusIcon status={running ? "running" : undefined} />
      </TraceIcon>
      <TraceTitle>{running ? "Thinking" : "Thought"}</TraceTitle>
    </TraceLine>
  );

  if (part.text.length === 0) {
    return line;
  }

  return (
    <TraceCollapsible>
      <TraceCollapsibleTrigger>{line}</TraceCollapsibleTrigger>
      <TraceCollapsibleContent className="whitespace-pre-wrap text-xs">
        {part.text}
      </TraceCollapsibleContent>
    </TraceCollapsible>
  );
}

export function extractTraceParts(message: UIMessage): TraceStepPart[] {
  return message.parts.filter(
    (part): part is TraceStepPart => isToolUIPart(part) || isReasoningUIPart(part),
  );
}

export function ChainOfThought({
  parts,
  isStreaming,
  hasReply,
}: {
  parts: TraceStepPart[];
  isStreaming: boolean;
  hasReply: boolean;
}) {
  const [open, setOpen] = useState<boolean>();

  if (parts.length === 0) {
    return null;
  }

  const running = isStreaming && !hasReply;
  const failedCount = parts.filter(
    (part) =>
      isToolUIPart(part) && (part.state === "output-error" || part.state === "output-denied"),
  ).length;
  const summaryStatus = running ? "running" : failedCount > 0 ? "error" : undefined;
  const summaryTitle = running
    ? "Researching EU AI Act"
    : `Researched in ${parts.length} ${parts.length === 1 ? "step" : "steps"}`;

  return (
    <Trace>
      <TraceCollapsible isExpanded={open ?? running} onExpandedChange={setOpen}>
        <TraceCollapsibleTrigger>
          <TraceLine status={summaryStatus}>
            <TraceIcon>
              <StatusIcon status={summaryStatus} />
            </TraceIcon>
            <TraceTitle>{summaryTitle}</TraceTitle>
          </TraceLine>
        </TraceCollapsibleTrigger>
        <TraceCollapsibleContent>
          <Trace>
            {parts.map((part, index) =>
              isToolUIPart(part) ? (
                <ToolStepRow key={part.toolCallId} part={part} streaming={isStreaming} />
              ) : (
                <ReasoningStepRow key={`reasoning-${index}`} part={part} streaming={isStreaming} />
              ),
            )}
          </Trace>
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  );
}
