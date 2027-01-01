// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "@/i18n";
import { CommandPalette, type CommandPaletteProps } from "./CommandPalette";

const mocks = vi.hoisted(() => ({
  setTheme: vi.fn(),
  setMotionPreference: vi.fn(),
  searchSessions: vi.fn(),
}));

vi.mock("@/themes", () => ({
  useTheme: () => ({
    themeName: "default",
    availableThemes: [
      { name: "default", label: "Default" },
      { name: "alt", label: "Alt" },
    ],
    setTheme: mocks.setTheme,
  }),
}));
vi.mock("@/hooks/useMotionPreference", () => ({
  useMotionPreference: () => ({
    enabled: true,
    preference: "system",
    setPreference: mocks.setMotionPreference,
  }),
}));
vi.mock("@/lib/api", () => ({
  api: { searchSessions: (...args: unknown[]) => mocks.searchSessions(...args) },
}));

const NAV_ITEMS = [
  { path: "/sessions", label: "Sessions" },
  { path: "/inbox", label: "Inbox" },
  { path: "/settings", label: "Settings" },
];

let container: HTMLDivElement;
let root: Root;

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname + location.search}</div>;
}

async function renderPalette(props: Partial<CommandPaletteProps> = {}) {
  const onClose = vi.fn();
  const onToggleSidebar = vi.fn();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={["/sessions"]}>
        <I18nProvider>
          <CommandPalette
            onClose={onClose}
            onToggleSidebar={onToggleSidebar}
            navItems={NAV_ITEMS}
            {...props}
          />
          <LocationProbe />
        </I18nProvider>
      </MemoryRouter>,
    );
  });
  return { onClose, onToggleSidebar };
}

function palette(): HTMLElement | null {
  return document.querySelector('[data-testid="command-palette"]');
}

function input(): HTMLInputElement {
  return document.querySelector('[role="combobox"]') as HTMLInputElement;
}

async function typeQuery(value: string) {
  const field = input();
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  )!.set!;
  await act(async () => {
    setter.call(field, value);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function pressKey(key: string) {
  await act(async () => {
    input().dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  });
}

beforeEach(() => {
  mocks.setTheme.mockReset();
  mocks.setMotionPreference.mockReset();
  mocks.searchSessions.mockReset();
  mocks.searchSessions.mockResolvedValue({ results: [] });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("CommandPalette", () => {
  it("lists navigation and actions when open", async () => {
    await renderPalette();
    const text = palette()?.textContent ?? "";
    expect(text).toContain("Navigate");
    expect(text).toContain("Sessions");
    expect(text).toContain("Inbox");
    expect(text).toContain("Actions");
    expect(text).toContain("Switch theme");
  });

  it("filters entries and Enter navigates to the highlighted route", async () => {
    await renderPalette();
    await typeQuery("inbox");
    const text = palette()?.textContent ?? "";
    expect(text).toContain("Inbox");
    expect(text).toContain("/inbox");
    await pressKey("Enter");
    expect(container.querySelector('[data-testid="location"]')?.textContent).toBe("/inbox");
  });

  it("Escape closes the palette", async () => {
    const { onClose } = await renderPalette();
    await pressKey("Escape");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("runs an action entry", async () => {
    const { onToggleSidebar } = await renderPalette();
    await typeQuery("collapse");
    await pressKey("Enter");
    expect(onToggleSidebar).toHaveBeenCalledTimes(1);
  });

  it("searches sessions through the FTS endpoint and opens the hit", async () => {
    mocks.searchSessions.mockResolvedValue({
      results: [
        {
          session_id: "abc123",
          title: "Weekly sync",
          preview: "notes",
          snippet: "action items",
        },
      ],
    });
    await renderPalette();
    await typeQuery("weekly");
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 260));
    });
    expect(mocks.searchSessions).toHaveBeenCalledWith("weekly");
    const text = palette()?.textContent ?? "";
    expect(text).toContain("Weekly sync");
    expect(text).toContain("Sessions");
    // Highlight the session row (after the nav entries, none match "weekly")
    await pressKey("Enter");
    expect(container.querySelector('[data-testid="location"]')?.textContent).toBe(
      "/chat?resume=abc123",
    );
  });
});
