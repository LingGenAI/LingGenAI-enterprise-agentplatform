// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import { InstallPrompt } from "./InstallPrompt";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeBeforeInstallPrompt() {
  const event = new Event("beforeinstallprompt", { cancelable: true });
  Object.assign(event, {
    prompt: async () => undefined,
    userChoice: Promise.resolve({ outcome: "accepted" }),
  });
  return event;
}

describe("InstallPrompt", () => {
  let container: HTMLDivElement;
  let root: Root;

  afterEach(async () => {
    await act(async () => root?.unmount());
    container?.remove();
  });

  async function render() {
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () => {
      root.render(<InstallPrompt />);
    });
  }

  it("stays hidden until the browser offers installation", async () => {
    await render();
    expect(container.querySelector("[data-testid=pwa-install]")).toBeNull();
  });

  it("shows on beforeinstallprompt, prompts on click, hides after appinstalled", async () => {
    await render();
    const event = makeBeforeInstallPrompt();
    await act(async () => {
      window.dispatchEvent(event);
    });
    const button = container.querySelector("[data-testid=pwa-install]");
    expect(button).not.toBeNull();
    expect(button?.textContent).toContain("安装到主屏幕");

    await act(async () => {
      button?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await act(async () => {
      window.dispatchEvent(new Event("appinstalled"));
    });
    expect(container.querySelector("[data-testid=pwa-install]")).toBeNull();
  });
});
