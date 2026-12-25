import { describe, expect, it } from "vite-plus/test";

import { injectCitationTags } from "#/lib/citations";

describe("injectCitationTags", () => {
  it("rewrites valid positive citation tags in prose", () => {
    expect(injectCitationTags("Annex III [cite:428] and Article 6 [cite:313].")).toBe(
      'Annex III <cite-ref provision="428"></cite-ref> and Article 6 <cite-ref provision="313"></cite-ref>.',
    );
  });

  it("leaves inline code and fenced code blocks untouched", () => {
    const input = [
      "Use `[cite:428]` in prose [cite:313].",
      "```txt",
      "Example [cite:99]",
      "```",
    ].join("\n");

    expect(injectCitationTags(input)).toBe(
      [
        'Use `[cite:428]` in prose <cite-ref provision="313"></cite-ref>.',
        "```txt",
        "Example [cite:99]",
        "```",
      ].join("\n"),
    );
  });

  it("ignores unclosed streaming code fences and invalid citation ids", () => {
    expect(injectCitationTags("Bad [cite:0] and [cite:abc]")).toBe("Bad [cite:0] and [cite:abc]");
    expect(injectCitationTags("```md\nStreaming [cite:42]")).toBe("```md\nStreaming [cite:42]");
  });
});
