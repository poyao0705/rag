const CODE_OR_CITE_PATTERN = /```[\s\S]*?(?:```|$)|`[^`\n]+`|\[cite:([1-9]\d*)\]/g;

export function injectCitationTags(markdown: string): string {
  return markdown.replace(CODE_OR_CITE_PATTERN, (match, id: string | undefined) =>
    id ? `<cite-ref provision="${id}"></cite-ref>` : match,
  );
}
