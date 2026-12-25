import { createEnv } from "@t3-oss/env-core";
import { z } from "zod";

export const env = createEnv({
  server: {
    BACKEND_URL: z.url().default("http://127.0.0.1:8000"),
  },
  runtimeEnv:
    typeof window === "undefined" ? { ...process.env, ...import.meta.env } : import.meta.env,
  emptyStringAsUndefined: true,
});
