import { cn } from "cn";
import { describe, expect, it } from "vite-plus/test";

import { sheetVariants } from "#/components/ui/sheet";

describe("sheetVariants", () => {
  it("allows caller width, max-width, and gap classes to override right-side defaults", () => {
    const classes = cn(sheetVariants({ side: "right" }), "w-full gap-0 sm:max-w-xl").split(" ");

    expect(classes).toContain("w-full");
    expect(classes).toContain("gap-0");
    expect(classes).toContain("sm:max-w-xl");
    expect(classes).not.toContain("w-3/4");
    expect(classes).not.toContain("gap-4");
    expect(classes).not.toContain("sm:max-w-sm");
  });

  it("allows caller height classes to override top and bottom defaults", () => {
    const classes = cn(sheetVariants({ side: "bottom" }), "h-1/2").split(" ");

    expect(classes).toContain("h-1/2");
    expect(classes).not.toContain("h-auto");
  });
});
