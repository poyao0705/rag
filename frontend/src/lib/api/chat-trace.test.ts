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
  it("joins deduped data-citations parts onto tool calls by toolCallId regardless of tool name", () => {
    const message = makeMessage([
      {
        type: "dynamic-tool",
        toolName: "search_ai_act",
        toolCallId: "call-1",
        state: "output-available",
        input: { query: "biometric" },
        output: "opaque backend payload",
      },
      {
        type: "data-citations",
        id: "call-1",
        data: [ARTICLE_5_CITATION, ARTICLE_5_CITATION, ANNEX_3_CITATION],
      },
      {
        type: "dynamic-tool",
        toolName: "custom_lookup",
        toolCallId: "call-2",
        state: "output-available",
        input: {},
        output: {},
      },
      {
        type: "data-citations",
        id: "call-2",
        data: [ARTICLE_5_CITATION],
      },
    ]);

    expect(extractTraceSteps(message, false)).toEqual([
      {
        id: "call-1",
        kind: "tool",
        status: "complete",
        title: "Ran search_ai_act",
        description: "2 sources",
        detail: {
          kind: "badges",
          badges: [
            { key: "citation-5", label: "Article 5 (oj-2024)" },
            { key: "citation-303", label: "Annex III (oj-2024)" },
          ],
        },
      },
      {
        id: "call-2",
        kind: "tool",
        status: "complete",
        title: "Ran custom_lookup",
        description: "1 source",
        detail: {
          kind: "badges",
          badges: [{ key: "citation-5", label: "Article 5 (oj-2024)" }],
        },
      },
    ]);
  });

  it("maps running, interrupted, errored, citation-free tools, and reasoning parts", () => {
    const runningMessage = makeMessage([
      {
        type: "reasoning",
        text: "Checking Annex III",
        state: "streaming",
      },
      {
        type: "dynamic-tool",
        toolName: "get_provision",
        toolCallId: "call-run",
        state: "input-available",
        input: { section_type: "annex", number: "III" },
      },
      {
        type: "dynamic-tool",
        toolName: "classify_ai_risk",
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

    expect(extractTraceSteps(runningMessage, true)).toEqual([
      {
        id: "reasoning-0",
        kind: "reasoning",
        status: "running",
        title: "Thinking",
        detail: { kind: "reasoning", text: "Checking Annex III" },
      },
      {
        id: "call-run",
        kind: "tool",
        status: "running",
        title: "Running get_provision",
      },
      {
        id: "call-err",
        kind: "tool",
        status: "error",
        title: "Failed to run classify_ai_risk",
        detail: { kind: "error", message: "upstream timeout" },
      },
    ]);

    expect(extractTraceSteps(runningMessage, false)[1]).toEqual({
      id: "call-run",
      kind: "tool",
      status: "error",
      title: "Failed to run get_provision",
    });
  });

  it("ignores malformed data-citations payloads without throwing", () => {
    const message = makeMessage([
      {
        type: "dynamic-tool",
        toolName: "search_ai_act",
        toolCallId: "call-bad",
        state: "output-available",
        input: {},
        output: {},
      },
      {
        type: "data-citations",
        id: "call-bad",
        data: "not-an-array",
      },
      {
        type: "data-citations",
        id: "call-bad",
        data: [{ title: "missing provision_id" }],
      },
    ]);

    expect(extractTraceSteps(message, false)).toEqual([
      {
        id: "call-bad",
        kind: "tool",
        status: "complete",
        title: "Ran search_ai_act",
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
  it("collects unique provision ids from data-citations parts and ignores raw tool outputs and invalid payloads", () => {
    const messages: UIMessage[] = [
      makeMessage([
        {
          type: "dynamic-tool",
          toolName: "search_ai_act",
          toolCallId: "call-1",
          state: "output-available",
          input: { query: "prohibited" },
          output: JSON.stringify({
            result: [{ citation: { ...ANNEX_3_CITATION, provision_id: 999 } }],
          }),
        },
        {
          type: "data-citations",
          id: "call-1",
          data: [ARTICLE_5_CITATION, ARTICLE_5_CITATION],
        },
        {
          type: "data-citations",
          data: [ANNEX_3_CITATION],
        },
        {
          type: "data-citations",
          id: "call-bad",
          data: { broken: true },
        },
      ]),
    ];

    expect([...extractRetrievedProvisionIds(messages)]).toEqual([5, 303]);
  });
});
