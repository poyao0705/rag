import type { UIMessage } from "ai";

const CODE_OR_CITE_PATTERN = /```[\s\S]*?(?:```|$)|`[^`\n]+`|\[cite:([1-9]\d*)\]/g;

export function injectCitationTags(markdown: string): string {
  return markdown.replace(CODE_OR_CITE_PATTERN, (match, id: string | undefined) =>
    id ? `<cite-ref provision="${id}"></cite-ref>` : match,
  );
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
