import { skipToken, useQuery } from "@tanstack/react-query";
import { ExternalLinkIcon, LoaderCircleIcon } from "lucide-react";

import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import {
  Sheet,
  SheetClose,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "#/components/ui/sheet";
import { fetchProvision, formatCitationLabel } from "#/lib/api/provisions";

export function ProvisionSheet({
  provisionId,
  onClose,
}: {
  provisionId: number | null;
  onClose: () => void;
}) {
  const query = useQuery({
    queryKey: ["provision", provisionId],
    queryFn: provisionId !== null ? ({ signal }) => fetchProvision(provisionId, signal) : skipToken,
    staleTime: Infinity,
    retry: false,
  });

  const provision = query.data;
  const heading = provision
    ? `${formatCitationLabel(provision.citation)} — ${provision.citation.title}`
    : provisionId !== null
      ? `Provision [cite:${provisionId}]`
      : "Provision";

  const chapterBreadcrumb =
    provision?.citation.chapter_number && provision.chapter_title
      ? `Chapter ${provision.citation.chapter_number} — ${provision.chapter_title}`
      : (provision?.chapter_title ?? null);

  const sectionBreadcrumb =
    provision?.section_number && provision.section_title
      ? `Section ${provision.section_number} — ${provision.section_title}`
      : (provision?.section_title ?? null);

  return (
    <Sheet
      side="right"
      isOpen={provisionId !== null}
      onOpenChange={(open) => {
        if (!open) {
          onClose();
        }
      }}
      className="w-full gap-0 sm:max-w-xl"
    >
      <SheetHeader className="border-b border-border pr-12">
        <SheetTitle className="text-base leading-snug">{heading}</SheetTitle>
        {provision ? (
          <div className="flex flex-wrap items-center gap-1.5 pt-1">
            <Badge variant="secondary">{provision.citation.document_version}</Badge>
            <Badge variant="outline">{provision.eli_id}</Badge>
          </div>
        ) : (
          <SheetDescription>
            {query.isError ? "Unable to load provision." : "Loading full EU AI Act provision…"}
          </SheetDescription>
        )}
        {chapterBreadcrumb || sectionBreadcrumb ? (
          <SheetDescription className="pt-1 text-xs">
            {[chapterBreadcrumb, sectionBreadcrumb].filter(Boolean).join(" · ")}
          </SheetDescription>
        ) : null}
      </SheetHeader>

      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
        {query.isPending ? (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <LoaderCircleIcon aria-hidden="true" className="size-4 animate-spin" />
            <span>Loading provision text…</span>
          </div>
        ) : query.isError ? (
          <div role="alert" className="flex flex-col items-start gap-3 text-sm text-destructive">
            <p className="m-0">{query.error.message}</p>
            <Button variant="outline" size="sm" onPress={() => void query.refetch()}>
              Retry
            </Button>
          </div>
        ) : provision ? (
          <div className="whitespace-pre-wrap text-sm leading-relaxed text-foreground">
            {provision.content}
          </div>
        ) : null}
      </div>

      <SheetFooter className="flex-row items-center justify-between border-t border-border">
        {provision ? (
          <a
            href={provision.citation.src_url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-primary underline-offset-4 hover:underline"
          >
            <span>View on EUR-Lex</span>
            <ExternalLinkIcon aria-hidden="true" className="size-3.5" />
            <span className="sr-only"> (opens in a new tab)</span>
          </a>
        ) : (
          <span />
        )}
        <SheetClose>Close</SheetClose>
      </SheetFooter>
    </Sheet>
  );
}
