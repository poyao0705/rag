import { z } from "zod";

export const CitationSchema = z.object({
  provision_id: z.number().int().positive(),
  document_version: z.string(),
  section_type: z.enum(["article", "annex", "recital"]),
  article_number: z.string().nullable().optional(),
  annex_number: z.string().nullable().optional(),
  recital_number: z.number().int().positive().nullable().optional(),
  chapter_number: z.string().nullable().optional(),
  title: z.string(),
  src_url: z.url({ protocol: /^https?$/ }),
});

export type Citation = z.infer<typeof CitationSchema>;

export const ProvisionDocumentSchema = z.object({
  eli_id: z.string(),
  content: z.string(),
  chapter_title: z.string().nullable().optional(),
  section_number: z.string().nullable().optional(),
  section_title: z.string().nullable().optional(),
  citation: CitationSchema,
});

export type ProvisionDocument = z.infer<typeof ProvisionDocumentSchema>;

export function formatCitationLabel(citation: Citation): string {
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

export async function fetchProvision(
  provisionId: number,
  signal?: AbortSignal,
): Promise<ProvisionDocument> {
  const response = await fetch(`/api/provisions/${provisionId}`, {
    headers: { accept: "application/json" },
    ...(signal !== undefined ? { signal } : {}),
  });

  if (response.status === 404) {
    throw new Error(`Provision ${provisionId} was not found.`);
  }
  if (!response.ok) {
    throw new Error(`Failed to load provision ${provisionId} (HTTP ${response.status}).`);
  }

  return ProvisionDocumentSchema.parse(await response.json());
}
