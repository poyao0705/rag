import {
  getToolOrDynamicToolName,
  isReasoningUIPart,
  isToolUIPart,
  type DynamicToolUIPart,
  type ReasoningUIPart,
  type ToolUIPart,
  type UIMessage,
} from "ai";
import { CircleAlertIcon, CircleCheckIcon, LoaderCircleIcon, WrenchIcon } from "lucide-react";
import { useState, type ReactNode } from "react";

import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "#/components/ui/trace";

type ToolPart = ToolUIPart | DynamicToolUIPart;
type StepStatus = "running" | "error" | "complete";

function getToolStatus(part: ToolPart, isStreaming: boolean): StepStatus {
  if (part.state === "output-available") {
    return "complete";
  }
  if (part.state === "output-error" || part.state === "output-denied" || !isStreaming) {
    return "error";
  }
  return "running";
}

function toLineStatus(status: StepStatus): "running" | "error" | undefined {
  return status === "complete" ? undefined : status;
}

function StatusIcon({ status, fallback }: { status: StepStatus; fallback?: ReactNode }) {
  if (status === "running") {
    return <LoaderCircleIcon className="animate-spin" />;
  }
  if (status === "error") {
    return <CircleAlertIcon />;
  }
  return fallback ?? <CircleCheckIcon />;
}

function ToolRow({ part, isStreaming }: { part: ToolPart; isStreaming: boolean }) {
  const status = getToolStatus(part, isStreaming);
  const verb = status === "running" ? "Running" : status === "error" ? "Failed to run" : "Ran";
  const line = (
    <TraceLine status={toLineStatus(status)}>
      <TraceIcon>
        <StatusIcon status={status} fallback={<WrenchIcon />} />
      </TraceIcon>
      <TraceTitle>{`${verb} ${getToolOrDynamicToolName(part)}`}</TraceTitle>
    </TraceLine>
  );

  if (part.state !== "output-error") {
    return line;
  }

  return (
    <TraceCollapsible>
      <TraceCollapsibleTrigger>{line}</TraceCollapsibleTrigger>
      <TraceCollapsibleContent>
        <p className="m-0 text-xs text-destructive">{part.errorText}</p>
      </TraceCollapsibleContent>
    </TraceCollapsible>
  );
}

function ReasoningRow({ part, isStreaming }: { part: ReasoningUIPart; isStreaming: boolean }) {
  const running = isStreaming && part.state === "streaming";
  const status: StepStatus = running ? "running" : "complete";
  const line = (
    <TraceLine status={toLineStatus(status)}>
      <TraceIcon>
        <StatusIcon status={status} />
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
      <TraceCollapsibleContent>
        <p className="m-0 whitespace-pre-wrap text-xs">{part.text}</p>
      </TraceCollapsibleContent>
    </TraceCollapsible>
  );
}

export function ChainOfThought({
  parts,
  isStreaming,
  isRunning,
}: {
  parts: UIMessage["parts"];
  isStreaming: boolean;
  isRunning: boolean;
}) {
  const [open, setOpen] = useState<boolean>();
  const steps = parts.filter(
    (part): part is ToolPart | ReasoningUIPart => isToolUIPart(part) || isReasoningUIPart(part),
  );

  if (steps.length === 0) {
    return null;
  }

  const hasError = steps.some(
    (part) => isToolUIPart(part) && getToolStatus(part, isStreaming) === "error",
  );
  const summaryStatus: StepStatus = isRunning ? "running" : hasError ? "error" : "complete";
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
            {steps.map((part, index) =>
              isToolUIPart(part) ? (
                <ToolRow key={part.toolCallId} part={part} isStreaming={isStreaming} />
              ) : (
                <ReasoningRow key={`reasoning-${index}`} part={part} isStreaming={isStreaming} />
              ),
            )}
          </Trace>
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  );
}
