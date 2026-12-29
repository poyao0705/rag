import { useChat } from "@ai-sdk/react";
import { createFileRoute } from "@tanstack/react-router";
import { ArrowUpIcon, LoaderCircleIcon, MessageCircleDashedIcon, RotateCwIcon } from "lucide-react";
import { createContext, useContext, useId, useRef, useState } from "react";
import { Streamdown, type AllowedTags, type Components } from "streamdown";

import { ChainOfThought } from "#/components/chat/ChainOfThought";
import { ProvisionSheet } from "#/components/chat/ProvisionSheet";
import { Bubble, BubbleContent } from "#/components/ui/bubble";
import { Button } from "#/components/ui/button";
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "#/components/ui/empty";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupTextarea,
} from "#/components/ui/input-group";
import { Message, MessageContent } from "#/components/ui/message";
import {
  MessageScroller,
  MessageScrollerButton,
  MessageScrollerContent,
  MessageScrollerItem,
  MessageScrollerProvider,
  MessageScrollerViewport,
} from "#/components/ui/message-scroller";
import { getMessageText, injectCitationTags } from "#/lib/citations";

export const Route = createFileRoute("/_app/chat")({
  component: Chat,
});

const ALLOWED_CITATION_TAGS: AllowedTags = {
  "cite-ref": ["provision"],
};

const SelectProvisionContext = createContext<((id: number) => void) | null>(null);

function CiteRef({ provision }: Record<string, unknown>) {
  const onSelectProvision = useContext(SelectProvisionContext);
  const provisionId = typeof provision === "string" ? Number(provision) : Number.NaN;
  if (!Number.isInteger(provisionId) || provisionId <= 0 || !onSelectProvision) {
    return null;
  }
  return (
    <button
      type="button"
      onClick={() => onSelectProvision(provisionId)}
      aria-label={`Inspect cited provision ${provisionId}`}
      className="mx-0.5 inline-flex cursor-pointer items-center rounded border border-border bg-muted px-1.5 py-0.5 align-baseline font-mono text-xs font-medium text-foreground transition-colors hover:bg-accent focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
    >
      {`[cite:${provisionId}]`}
    </button>
  );
}

const MARKDOWN_COMPONENTS: Components = {
  "cite-ref": CiteRef,
};

function ChatComposer({ disabled, onSend }: { disabled: boolean; onSend: (text: string) => void }) {
  const [input, setInput] = useState("");
  const inputId = useId();
  const formRef = useRef<HTMLFormElement>(null);
  const lastCompositionEndAtRef = useRef<number | null>(null);
  const canSend = input.trim().length > 0 && !disabled;

  return (
    <form
      ref={formRef}
      className="w-full"
      onSubmit={(event) => {
        event.preventDefault();
        const text = input.trim();
        if (!text || disabled) {
          return;
        }
        onSend(text);
        setInput("");
      }}
    >
      <label htmlFor={inputId} className="sr-only">
        Message
      </label>
      <InputGroup className="bg-background">
        <InputGroupTextarea
          id={inputId}
          value={input}
          onChange={(event) => setInput(event.currentTarget.value)}
          onCompositionEnd={(event) => {
            lastCompositionEndAtRef.current = event.timeStamp;
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              if (event.nativeEvent.isComposing) {
                return;
              }
              if (
                lastCompositionEndAtRef.current !== null &&
                Math.abs(event.timeStamp - lastCompositionEndAtRef.current) < 50
              ) {
                return;
              }
              formRef.current?.requestSubmit();
            }
          }}
          placeholder="Ask about the EU AI Act..."
          className="min-h-14"
        />
        <InputGroupAddon align="block-end" className="pt-1">
          <InputGroupButton
            type="submit"
            variant="default"
            size="icon-sm"
            isDisabled={!canSend}
            className="ml-auto"
          >
            <ArrowUpIcon aria-hidden="true" />
            <span className="sr-only">Send message</span>
          </InputGroupButton>
        </InputGroupAddon>
      </InputGroup>
    </form>
  );
}

function Chat() {
  const { messages, sendMessage, setMessages, status, error } = useChat({ throttle: 50 });
  const [selectedProvisionId, setSelectedProvisionId] = useState<number | null>(null);
  const isBusy = status === "submitted" || status === "streaming";
  const showPendingIndicator = status === "submitted" && messages.at(-1)?.role !== "assistant";

  return (
    <main className="mx-auto flex min-h-0 w-full max-w-3xl flex-1 flex-col px-4 py-4 sm:py-6">
      <SelectProvisionContext value={setSelectedProvisionId}>
        <MessageScrollerProvider autoScroll>
          <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-hidden rounded-2xl border border-border bg-card/85 shadow-sm backdrop-blur">
            <div className="flex items-center justify-between gap-4 border-b border-border px-6 py-4">
              <div className="flex flex-col gap-0.5">
                <h1 className="m-0 text-base font-semibold tracking-tight text-foreground">
                  EU AI Act Assistant
                </h1>
                <p className="m-0 text-sm text-muted-foreground">
                  Ask about provisions, obligations, or AI risk tiers.
                </p>
              </div>
              <Button
                variant="outline"
                size="icon-sm"
                aria-label="Reset conversation"
                isDisabled={isBusy || messages.length === 0}
                onPress={() => {
                  setSelectedProvisionId(null);
                  setMessages([]);
                }}
              >
                <RotateCwIcon aria-hidden="true" />
              </Button>
            </div>

            <div className="min-h-0 flex-1">
              {messages.length === 0 ? (
                <Empty className="h-full overflow-y-auto">
                  <EmptyHeader>
                    <EmptyMedia variant="icon">
                      <MessageCircleDashedIcon aria-hidden="true" />
                    </EmptyMedia>
                    <EmptyTitle>Start a conversation</EmptyTitle>
                    <EmptyDescription>
                      Ask a question about the EU AI Act or describe an AI system to assess its risk
                      category.
                    </EmptyDescription>
                  </EmptyHeader>
                </Empty>
              ) : (
                <MessageScroller>
                  <MessageScrollerViewport>
                    <MessageScrollerContent aria-busy={isBusy} className="gap-6 px-6 py-4">
                      {messages.map((message, index) => {
                        const text = getMessageText(message);
                        if (message.role === "user") {
                          return (
                            <MessageScrollerItem
                              key={message.id}
                              messageId={message.id}
                              scrollAnchor
                            >
                              <Message align="end">
                                <MessageContent>
                                  <Bubble align="end" variant="muted">
                                    <BubbleContent className="whitespace-pre-wrap">
                                      {text}
                                    </BubbleContent>
                                  </Bubble>
                                </MessageContent>
                              </Message>
                            </MessageScrollerItem>
                          );
                        }

                        const isMessageStreaming = isBusy && index === messages.length - 1;

                        return (
                          <MessageScrollerItem key={message.id} messageId={message.id}>
                            <Message>
                              <MessageContent className="gap-3">
                                <ChainOfThought
                                  parts={message.parts}
                                  isStreaming={isMessageStreaming}
                                  isRunning={isMessageStreaming && text.length === 0}
                                />
                                {text ? (
                                  <Streamdown
                                    isAnimating={isMessageStreaming}
                                    allowedTags={ALLOWED_CITATION_TAGS}
                                    components={MARKDOWN_COMPONENTS}
                                    className="space-y-3 text-sm leading-relaxed"
                                  >
                                    {injectCitationTags(text)}
                                  </Streamdown>
                                ) : null}
                              </MessageContent>
                            </Message>
                          </MessageScrollerItem>
                        );
                      })}

                      {showPendingIndicator ? (
                        <MessageScrollerItem messageId="pending-assistant">
                          <Message>
                            <MessageContent>
                              <div className="inline-flex items-center gap-2 text-sm text-muted-foreground">
                                <LoaderCircleIcon
                                  aria-hidden="true"
                                  className="size-4 animate-spin"
                                />
                                <span>Thinking…</span>
                              </div>
                            </MessageContent>
                          </Message>
                        </MessageScrollerItem>
                      ) : null}
                    </MessageScrollerContent>
                  </MessageScrollerViewport>
                  <MessageScrollerButton />
                </MessageScroller>
              )}
            </div>

            <div className="flex flex-col gap-2 px-6 pb-6">
              {error ? (
                <p role="alert" className="m-0 text-sm text-destructive">
                  {error.message}
                </p>
              ) : null}
              <ChatComposer
                disabled={isBusy}
                onSend={(text) => {
                  void sendMessage({ text });
                }}
              />
            </div>
          </div>
        </MessageScrollerProvider>
      </SelectProvisionContext>

      <ProvisionSheet
        provisionId={selectedProvisionId}
        onClose={() => setSelectedProvisionId(null)}
      />
    </main>
  );
}
