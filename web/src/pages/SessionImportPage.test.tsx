// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "@/i18n";
import SessionImportPage from "./SessionImportPage";

const mocks = vi.hoisted(() => ({
  connect: vi.fn(),
  request: vi.fn(),
  close: vi.fn(),
}));

vi.mock("@/lib/gatewayClient", () => ({
  GatewayClient: class {
    connect() {
      return mocks.connect();
    }
    request(method: string, params: unknown) {
      return mocks.request(method, params);
    }
    close() {
      return mocks.close();
    }
  },
}));
vi.mock("@/contexts/useProfileScope", () => ({
  useProfileScope: () => ({ profile: "default" }),
}));

let container: HTMLDivElement;
let root: Root;

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname + location.search}</div>;
}

async function renderPage() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={["/session-import"]}>
        <I18nProvider>
          <SessionImportPage />
          <LocationProbe />
        </I18nProvider>
      </MemoryRouter>,
    );
  });
}

beforeEach(() => {
  mocks.connect.mockReset();
  mocks.request.mockReset();
  mocks.close.mockReset();
  mocks.connect.mockResolvedValue(undefined);
  mocks.request.mockImplementation((method: string) => {
    if (method === "session.foreign.list") {
      return Promise.resolve({
        sessions: [
          {
            id: "foreign-1",
            source: "claude",
            label: "Claude log",
            title: "Refactor billing",
            cwd: "/repo",
            mtime: 1,
            turn_count: 12,
            excerpt: "first lines",
          },
        ],
        next_offset: null,
        host: "localhost",
        unreadable: 0,
      });
    }
    if (method === "session.foreign.preview") {
      return Promise.resolve({
        messages: [{ role: "user", content: "preview line" }],
        total: 1,
        truncated: false,
        already_imported: null,
        cwd: "/repo",
      });
    }
    if (method === "session.foreign.import") {
      return Promise.resolve({ session_id: "sess_imported", already_imported: false });
    }
    return Promise.reject(new Error(`unexpected ${method}`));
  });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("SessionImportPage", () => {
  it("lists foreign sessions and requests them with the active profile", async () => {
    await renderPage();
    expect(mocks.request).toHaveBeenCalledWith("session.foreign.list", {
      limit: 50,
      offset: 0,
      profile: "default",
    });
    const list = container.querySelector('[data-testid="session-import-list"]');
    expect(list?.textContent).toContain("Refactor billing");
    expect(list?.textContent).toContain("12 turns");
    expect(list?.textContent).toContain("claude");
  });

  it("previews the selected session and imports it into the chat route", async () => {
    await renderPage();
    const row = container.querySelector('[data-testid="session-import-list"] button');
    expect(row).toBeTruthy();
    await act(async () => {
      (row as HTMLButtonElement).click();
    });
    const messages = container.querySelector('[data-testid="session-import-messages"]');
    expect(messages?.textContent).toContain("preview line");
    expect(mocks.request).toHaveBeenCalledWith("session.foreign.preview", {
      id: "foreign-1",
      profile: "default",
    });

    const importButton = Array.from(container.querySelectorAll("button")).find(
      (node) => node.textContent?.includes("Import session"),
    );
    expect(importButton).toBeTruthy();
    await act(async () => {
      (importButton as HTMLButtonElement).click();
    });
    expect(mocks.request).toHaveBeenCalledWith("session.foreign.import", {
      id: "foreign-1",
      profile: "default",
    });
    expect(container.querySelector('[data-testid="location"]')?.textContent).toBe(
      "/chat?resume=sess_imported",
    );
  });

  it("surfaces a list error", async () => {
    mocks.request.mockImplementation(() =>
      Promise.reject(new Error("gateway refused")),
    );
    await renderPage();
    expect(container.querySelector('[data-testid="session-import-error"]')?.textContent).toContain(
      "gateway refused",
    );
  });
});
