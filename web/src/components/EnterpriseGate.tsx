import { Suspense, lazy, useEffect, useState, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router";
import { adoptEnterpriseSession, controlPlaneToken, isControlPlaneConfigured } from "@/lib/control-plane";

const EnterpriseLoginPage = lazy(() => import("@/pages/EnterpriseLoginPage"));

/**
 * 企业登录门控（R7.1）。
 *
 * 三种形态，按部署与登录状态自动切换：
 * - 未部署控制面（未注入 `VITE_CONTROL_PLANE_URL`）→ 完全保持上游 dashboard 行为；
 * - dashboard 以企业账号（eap-local provider）签入 → 自动从 `/api/auth/me` 领受
 *   控制面会话后放行，员工只见一次登录；
 * - 两边都没有会话（本地开发或领受失败）→ 品牌化登录页（组织/用户名/密码）。
 */
export function EnterpriseGate({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  const [adopt, setAdopt] = useState<"pending" | "adopted" | "failed">("pending");

  const onLoginPage = pathname.replace(/\/$/, "").endsWith("/login");

  useEffect(() => {
    if (!isControlPlaneConfigured()) return;
    let cancelled = false;
    void adoptEnterpriseSession().then((ok) => {
      if (!cancelled) setAdopt(ok ? "adopted" : "failed");
    });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!isControlPlaneConfigured()) return <>{children}</>;

  if (adopt === "adopted") {
    // 单次登录已领受：直接进入 dashboard（停在 /login 时先送回主页）。
    return onLoginPage ? <Navigate to="/" replace /> : <>{children}</>;
  }
  if (adopt === "failed" && controlPlaneToken()) return <>{children}</>;
  if (adopt === "failed") {
    return onLoginPage ? (
      <Suspense fallback={null}>
        <EnterpriseLoginPage />
      </Suspense>
    ) : (
      <Navigate to="/login" replace />
    );
  }
  // pending：正在向 dashboard 询问企业会话，短暂空白即可（一次 /api/auth/me 往返）。
  return null;
}
