import { createEnv } from "@t3-oss/env-core";
import { z } from "zod";

export const env = createEnv({
  server: {
    SERVER_URL: z.url().optional(),
    BACKEND_URL: z.url().default("http://127.0.0.1:8000"),
  },
  clientPrefix: "VITE_",
  client: {
    VITE_APP_TITLE: z.string().min(1).optional(),
  },
  runtimeEnv:
    typeof window === "undefined" ? { ...process.env, ...import.meta.env } : import.meta.env,
  emptyStringAsUndefined: true,
});
