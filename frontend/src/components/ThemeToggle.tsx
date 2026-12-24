import { useHydrated } from "@tanstack/react-router";
import { useTheme } from "@lonik/themer";

export default function ThemeToggle() {
  const { theme, setTheme } = useTheme();
  const hydrated = useHydrated();
  const mode = hydrated ? theme : undefined;
  let nextMode: "light" | "dark" | "system" = "light";
  if (mode === "light") {
    nextMode = "dark";
  }
  if (mode === "dark") {
    nextMode = "system";
  }
  let modeLabel = "Theme";
  if (mode === "system") {
    modeLabel = "Auto";
  }
  if (mode === "dark") {
    modeLabel = "Dark";
  }
  if (mode === "light") {
    modeLabel = "Light";
  }
  const label = mode ? `Theme mode: ${mode}. Click to switch mode.` : "Switch theme";
  return (
    <button
      type="button"
      onClick={() => setTheme(nextMode)}
      aria-label={label}
      title={label}
      className="rounded-full border border-[var(--chip-line)] bg-[var(--chip-bg)] px-3 py-1.5 text-sm font-semibold text-[var(--sea-ink)] shadow-[0_8px_22px_rgba(30,90,72,0.08)] transition hover:-translate-y-0.5"
    >
      {modeLabel}
    </button>
  );
}
