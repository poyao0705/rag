import type { UIMessage } from "ai";
import { describe, expect, it } from "vite-plus/test";

import {
  extractRetrievedProvisionIds,
  extractTraceSteps,
  getMessageText,
} from "#/lib/api/chat-trace";

const ARTICLE_5_CITATION = {
  provision_id: 5,
  document_version: "oj-2024",
  section_type: "article" as const,
  article_number: "5",
  annex_number: null,
  recital_number: null,
  chapter_number: "II",
  title: "Prohibited AI practices",
  src_url: "https://eur-lex.europa.eu/eli/reg/2024/1689/oj",
};

const ANNEX_3_CITATION = {
  provision_id: 303,
  document_version: "oj-2024",
  section_type: "annex" as const,
  article_number: null,
  annex_number: "III",
  recital_number: null,
  chapter_number: null,
  title: "High-risk AI systems referred to in Article 6(2)",
  src_url: "https://eur-lex.europa.eu/eli/reg/2024/1689/oj",
};

function makeMessage(parts: UIMessage["parts"]): UIMessage {
  return {
    id: "msg-1",
    role: "assistant",
    parts,
  };
}

describe("extractTraceSteps", () => {
  it("unwraps FastMCP stringified result envelopes and dedupes search citations", () => {
    const message = makeMessage([
      {
        type: "dynamic-tool",
        toolName: "search_ai_act",
        toolCallId: "call-search",
        state: "output-available",
        input: {
          query: "biometric categorization",
          document_version: "oj-2024",
        },
        output: JSON.stringify({
          result: [
            { citation: ARTICLE_5_CITATION },
            { citation: ARTICLE_5_CITATION },
            { citation: ANNEX_3_CITATION },
          ],
        }),
      },
    ]);

    expect(extractTraceSteps(message, false)).toEqual([
      {
        id: "call-search",
        kind: "search",
        status: "complete",
        title: 'Searched EU AI Act for "biometric categorization"',
        description: "2 sources",
        detail: {
          kind: "badges",
          badges: [
            { key: "citation-5", label: "Article 5 (oj-2024)", tone: "secondary" },
            { key: "citation-303", label: "Annex III (oj-2024)", tone: "secondary" },
          ],
        },
      },
    ]);
  });

  it("maps get_provision without requiring unused backend fields like eli_id", () => {
    const runningMessage = makeMessage([
      {
        type: "dynamic-tool",
        toolName: "get_provision",
        toolCallId: "call-prov-run",
        state: "input-available",
        input: { section_type: "annex", number: "III" },
      },
    ]);

    expect(extractTraceSteps(runningMessage, true)).toEqual([
      {
        id: "call-prov-run",
        kind: "provision",
        status: "running",
        title: "Reading Annex III",
      },
    ]);

    const doneMessage = makeMessage([
      {
        type: "dynamic-tool",
        toolName: "get_provision",
        toolCallId: "call-prov-done",
        state: "output-available",
        input: { section_type: "article", number: 5 },
        output: { citation: ARTICLE_5_CITATION },
      },
    ]);

    expect(extractTraceSteps(doneMessage, false)).toEqual([
      {
        id: "call-prov-done",
        kind: "provision",
        status: "complete",
        title: "Read Article 5",
        description: "oj-2024",
        detail: { kind: "text", text: "Prohibited AI practices" },
      },
    ]);
  });

  it("maps classify_ai_risk with tone, rounded confidence, and deduped citations", () => {
    const message = makeMessage([
      {
        type: "dynamic-tool",
        toolName: "classify_ai_risk",
        toolCallId: "call-risk",
        state: "output-available",
        input: { use_case: "social scoring" },
        output: {
          category: "prohibited",
          confidence: 0.946,
          citations: [ARTICLE_5_CITATION, ARTICLE_5_CITATION],
        },
      },
    ]);

    expect(extractTraceSteps(message, false)).toEqual([
      {
        id: "call-risk",
        kind: "risk",
        status: "complete",
        title: "Classified AI risk",
        description: "Prohibited · 95%",
        detail: {
          kind: "badges",
          badges: [
            { key: "risk-category", label: "Prohibited (95%)", tone: "destructive" },
            { key: "citation-5", label: "Article 5 (oj-2024)", tone: "secondary" },
          ],
        },
      },
    ]);
  });

  it("maps tool errors, interrupted calls, unknown tools, and reasoning parts", () => {
    const message = makeMessage([
      {
        type: "reasoning",
        text: "Checking Annex III",
        state: "streaming",
      },
      {
        type: "dynamic-tool",
        toolName: "unknown_tool",
        toolCallId: "call-err",
        state: "output-error",
        input: {},
        errorText: "upstream timeout",
      },
      {
        type: "text",
        text: "Ignored final answer",
      },
    ]);

    expect(extractTraceSteps(message, true)).toEqual([
      {
        id: "reasoning-0",
        kind: "reasoning",
        status: "running",
        title: "Thinking",
        detail: { kind: "reasoning", text: "Checking Annex III" },
      },
      {
        id: "call-err",
        kind: "tool",
        status: "error",
        title: "Failed to run unknown_tool",
        detail: { kind: "error", message: "upstream timeout" },
      },
    ]);
  });
});

describe("getMessageText", () => {
  it("drops text streamed before data-model-response-rejected", () => {
    const message = makeMessage([
      { type: "text", text: "Bad [cite:999]." },
      {
        type: "data-model-response-rejected",
        data: { run_step: 2, attempt: 1, outcome: "retried", cause: "model_retry" },
      },
      { type: "text", text: "Good [cite:5]." },
    ]);

    expect(getMessageText(message)).toBe("Good [cite:5].");
  });

  it("joins all text parts when no rejection occurred", () => {
    const message = makeMessage([
      { type: "text", text: "Part one. " },
      { type: "text", text: "Part two." },
    ]);

    expect(getMessageText(message)).toBe("Part one. Part two.");
  });
});

describe("extractRetrievedProvisionIds", () => {
  it("collects unique provision ids across search, get_provision, and classify_ai_risk outputs", () => {
    const messages: UIMessage[] = [
      makeMessage([
        {
          type: "dynamic-tool",
          toolName: "search_ai_act",
          toolCallId: "call-1",
          state: "output-available",
          input: { query: "prohibited" },
          output: JSON.stringify({ result: [{ citation: ARTICLE_5_CITATION }] }),
        },
        {
          type: "dynamic-tool",
          toolName: "get_provision",
          toolCallId: "call-2",
          state: "output-available",
          input: { section_type: "annex", number: "III" },
          output: { citation: ANNEX_3_CITATION },
        },
        {
          type: "dynamic-tool",
          toolName: "classify_ai_risk",
          toolCallId: "call-3",
          state: "output-error",
          input: { use_case: "bad" },
          errorText: "boom",
        },
      ]),
    ];

    expect([...extractRetrievedProvisionIds(messages)]).toEqual([5, 303]);
  });
});
