// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "@/i18n";
import SettingsPage from "./SettingsPage";

const mocks = vi.hoisted(() => ({
  setTheme: vi.fn(),
  setFont: vi.fn(),
  setPreference: vi.fn(),
}));

vi.mock("@/themes", () => ({
  useTheme: () => ({
    themeName: "default",
    availableThemes: [
      { name: "default", label: "Default" },
      { name: "light", label: "Light" },
    ],
    setTheme: mocks.setTheme,
    fontId: "mono",
    fontChoices: [
      { id: "mono", label: "Mono", category: "mono", stack: "monospace" },
      { id: "sans", label: "Sans", category: "sans", stack: "sans-serif" },
    ],
    setFont: mocks.setFont,
  }),
}));
vi.mock("@/hooks/useMotionPreference", () => ({
  useMotionPreference: () => ({
    enabled: true,
    preference: "system",
    setPreference: mocks.setPreference,
  }),
}));

let container: HTMLDivElement;
let root: Root;

function buttonByText(label: string): HTMLButtonElement {
  const found = Array.from(container.querySelectorAll("button")).find(
    (node) => node.textContent?.trim() === label,
  );
  if (!found) throw new Error(`button not found: ${label}`);
  return found as HTMLButtonElement;
}

beforeEach(() => {
  mocks.setTheme.mockReset();
  mocks.setFont.mockReset();
  mocks.setPreference.mockReset();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

async function renderPage() {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <I18nProvider>
          <SettingsPage />
        </I18nProvider>
      </MemoryRouter>,
    );
  });
}

describe("SettingsPage", () => {
  it("renders the appearance section and grouped links", async () => {
    await renderPage();
    const appearance = container.querySelector('[data-testid="settings-appearance"]');
    expect(appearance?.textContent).toContain("Appearance");
    expect(appearance?.textContent).toContain("Theme");
    expect(appearance?.textContent).toContain("Motion");

    const links = container.querySelector('[data-testid="settings-links"]');
    const hrefs = Array.from(links?.querySelectorAll("a") ?? []).map((a) =>
      a.getAttribute("href"),
    );
    expect(hrefs).toContain("/models");
    expect(hrefs).toContain("/mcp");
    expect(hrefs).toContain("/inbox");
    expect(hrefs).toContain("/config");
  });

  it("switches theme, font and motion", async () => {
    await renderPage();
    await act(async () => buttonByText("Light").click());
    expect(mocks.setTheme).toHaveBeenCalledWith("light");

    await act(async () => buttonByText("Sans").click());
    expect(mocks.setFont).toHaveBeenCalledWith("sans");

    await act(async () => buttonByText("Off").click());
    expect(mocks.setPreference).toHaveBeenCalledWith("off");
  });

  it("marks the active theme and font as pressed", async () => {
    await renderPage();
    expect(buttonByText("Default").getAttribute("aria-pressed")).toBe("true");
    expect(buttonByText("Light").getAttribute("aria-pressed")).toBe("false");
    expect(buttonByText("Mono").getAttribute("aria-pressed")).toBe("true");
  });
});
