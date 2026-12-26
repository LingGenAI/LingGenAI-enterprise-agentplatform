import type { LicenseState } from "@/lib/api";
import { Link } from "react-router";
import { Icon } from "./Icon";

const phases: Record<string, string> = {
  active: "已激活",
  trial: "试用中",
  grace: "宽限期",
  expired: "已到期",
};
const editions: Record<string, string> = {
  standard: "标准版",
  professional: "专业版",
  enterprise: "企业版",
};

export function LicenseSummary({ state, compact = false }: { state: LicenseState; compact?: boolean }) {
  const { phase, active_users: used, seats, edition, usable } = state;
  const ratio = seats > 0 ? Math.min(100, (used / seats) * 100) : 0;
  const expiry = phase === "grace" ? state.grace_until : (state.valid_until ?? state.expires_at);
  return (
    <section className="card entitlement">
      <div className="section-title">
        <h2>
          <Icon name="license" />
          {compact ? "软件许可" : "当前授权"}
        </h2>
        {compact && (
          <Link to="/license">
            管理许可 <Icon name="next" />
          </Link>
        )}
      </div>
      <div className="license-body">
        <div className="ring">
          <svg viewBox="0 0 120 120" aria-hidden="true">
            <circle cx="60" cy="60" r="53" />
            <circle cx="60" cy="60" r="53" pathLength="100" strokeDasharray={`${ratio} 100`} />
          </svg>
          <div>
            <b>{used}</b> / {seats}
            <small>已用席位</small>
          </div>
        </div>
        <div className="terms">
          <div className="actions">
            <strong>
              {edition ? (editions[edition] ?? edition) : phase === "trial" ? "试用版" : "平台许可"}
            </strong>
            <span className={`badge ${!usable ? "warn" : phase === "grace" ? "pending" : "ok"}`}>
              {phases[phase] ?? phase}
            </span>
          </div>
          <div>
            {phase === "grace" ? "宽限期至" : "有效至"} <b>{expiry ?? "—"}</b>
          </div>
          <div>{used > seats ? `已超出 ${used - seats} 席` : `剩余 ${seats - used} 席`}</div>
        </div>
      </div>
      {!compact && (state.customer || state.serial_no || phase !== "trial") && (
        <div className="license-details">
          {state.customer && <div>授权客户　{state.customer}</div>}
          {state.serial_no && (
            <div>
              序列号　<code>{state.serial_no}</code>
            </div>
          )}
          <div>{state.usable ? state.detail : `当前不可用：${state.detail}`}</div>
        </div>
      )}
    </section>
  );
}
