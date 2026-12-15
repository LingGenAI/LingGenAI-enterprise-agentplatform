import { useEffect, useState } from "react";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: string }>;
}

/**
 * PWA 安装提示：浏览器触发 beforeinstallprompt 时展示「安装到主屏幕」。
 * 不伪造安装能力：不支持 PWA 的浏览器（如未配置的 iOS Safari）不显示入口。
 */
export function InstallPrompt() {
  const [deferred, setDeferred] = useState<BeforeInstallPromptEvent | null>(null);
  const [installed, setInstalled] = useState(false);

  useEffect(() => {
    const onPrompt = (event: Event) => {
      event.preventDefault();
      setDeferred(event as BeforeInstallPromptEvent);
    };
    const onInstalled = () => {
      setInstalled(true);
      setDeferred(null);
    };
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);
    return () => {
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  if (!deferred || installed) return null;

  return (
    <button
      type="button"
      data-testid="pwa-install"
      onClick={() => {
        void deferred.prompt();
        void deferred.userChoice.finally(() => setDeferred(null));
      }}
      style={{
        position: "fixed",
        right: 16,
        bottom: 16,
        zIndex: 50,
        borderRadius: 20,
        border: "1px solid var(--border, #3b82f6)",
        background: "var(--brand, #0a1628)",
        color: "#fff",
        padding: "10px 16px",
        cursor: "pointer",
      }}
    >
      安装到主屏幕
    </button>
  );
}
