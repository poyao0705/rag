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
import type {
  TraceStep,
  TraceStepDetail,
  TraceStepKind,
  TraceStepStatus,
} from "#/lib/api/chat-trace";

function toLineStatus(status: TraceStepStatus): "running" | "error" | undefined {
  return status === "complete" ? undefined : status;
}

function StepKindIcon({ kind }: { kind: TraceStepKind }) {
  switch (kind) {
    case "search":
      return <SearchIcon />;
    case "provision":
      return <BookOpenIcon />;
    case "risk":
      return <ScaleIcon />;
    case "tool":
      return <WrenchIcon />;
    case "reasoning":
      return <CircleCheckIcon />;
  }
}

function StatusIcon({ status, fallback }: { status: TraceStepStatus; fallback?: ReactNode }) {
  if (status === "running") {
    return <LoaderCircleIcon className="animate-spin" />;
  }
  if (status === "error") {
    return <CircleAlertIcon />;
  }
  return fallback ?? <CircleCheckIcon />;
}

function StepDetailContent({ detail }: { detail: TraceStepDetail }) {
  switch (detail.kind) {
    case "error":
      return <p className="m-0 text-xs text-destructive">{detail.message}</p>;
    case "text":
      return <p className="m-0 text-xs text-muted-foreground">{detail.text}</p>;
    case "reasoning":
      return <p className="m-0 whitespace-pre-wrap text-xs">{detail.text}</p>;
    case "badges":
      return (
        <div className="flex flex-wrap gap-1.5">
          {detail.badges.map((badge) => (
            <Badge key={badge.key} variant={badge.tone}>
              {badge.label}
            </Badge>
          ))}
        </div>
      );
  }
}

function TraceStepRow({ step }: { step: TraceStep }) {
  const line = (
    <TraceLine status={toLineStatus(step.status)}>
      <TraceIcon>
        <StatusIcon status={step.status} fallback={<StepKindIcon kind={step.kind} />} />
      </TraceIcon>
      <TraceTitle>{step.title}</TraceTitle>
      {step.description ? <TraceDescription>{step.description}</TraceDescription> : null}
    </TraceLine>
  );

  if (!step.detail) {
    return line;
  }

  return (
    <TraceCollapsible>
      <TraceCollapsibleTrigger>{line}</TraceCollapsibleTrigger>
      <TraceCollapsibleContent>
        <StepDetailContent detail={step.detail} />
      </TraceCollapsibleContent>
    </TraceCollapsible>
  );
}

export function ChainOfThought({
  steps,
  isRunning,
}: {
  steps: readonly TraceStep[];
  isRunning: boolean;
}) {
  const [open, setOpen] = useState<boolean>();

  if (steps.length === 0) {
    return null;
  }

  const hasError = steps.some((step) => step.status === "error");
  const summaryStatus: TraceStepStatus = isRunning ? "running" : hasError ? "error" : "complete";
  const summaryTitle = isRunning
    ? "Researching EU AI Act"
    : `Researched in ${steps.length} ${steps.length === 1 ? "step" : "steps"}`;

  return (
    <Trace>
      <TraceCollapsible isExpanded={open ?? isRunning} onExpandedChange={setOpen}>
        <TraceCollapsibleTrigger>
          <TraceLine status={toLineStatus(summaryStatus)}>
            <TraceIcon>
              <StatusIcon status={summaryStatus} />
            </TraceIcon>
            <TraceTitle>{summaryTitle}</TraceTitle>
          </TraceLine>
        </TraceCollapsibleTrigger>
        <TraceCollapsibleContent>
          <Trace>
            {steps.map((step) => (
              <TraceStepRow key={step.id} step={step} />
            ))}
          </Trace>
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  );
}
