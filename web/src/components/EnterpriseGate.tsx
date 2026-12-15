import { Suspense, lazy, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router";
import { controlPlaneToken, isControlPlaneConfigured } from "@/lib/control-plane";

const EnterpriseLoginPage = lazy(() => import("@/pages/EnterpriseLoginPage"));

/**
 * 企业登录门控：仅在部署配置了控制面地址时启用（R7.1）。
 * 未配置时完全保持上游 dashboard 行为；配置后未登录一律先到品牌化登录页。
 */
export function EnterpriseGate({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  if (!isControlPlaneConfigured()) return <>{children}</>;

  const onLoginPage = pathname.replace(/\/$/, "").endsWith("/login");
  if (onLoginPage) {
    return (
      <Suspense fallback={null}>
        <EnterpriseLoginPage />
      </Suspense>
    );
  }
  if (!controlPlaneToken()) {
    return <Navigate to="/login" replace />;
  }
  return <>{children}</>;
}
