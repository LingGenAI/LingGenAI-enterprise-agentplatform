import { useCallback, useState } from "react";
import { ApiError } from "@/lib/api";

/** 页面级操作包装：统一错误呈现，401 时回登录页。 */
export function useAuthError() {
  const [error, setError] = useState("");
  const [pending, setPending] = useState(0);

  const run = useCallback(async (action: () => Promise<unknown>) => {
    setPending(n => n + 1);
    setError("");
    try {
      await action();
    } catch (exc) {
      if (exc instanceof ApiError && exc.status === 401) {
        window.location.assign("/login");
        return;
      }
      setError(exc instanceof Error ? exc.message : "操作失败");
    } finally {
      setPending(n => n - 1);
    }
  }, []);

  return { error, run, loading: pending > 0 };
}
