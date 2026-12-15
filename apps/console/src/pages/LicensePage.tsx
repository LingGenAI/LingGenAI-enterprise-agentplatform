import { PageHeader } from "@/components/common";

/**
 * License 页（R7.2 导航位）：License 商业化由阶段 6 交付（6.1 厂商签发 CLI、
 * 6.2 产品侧校验与席位门控）。本页明确当前状态，不展示伪造的许可数据。
 */
export default function LicensePage() {
  return (
    <div>
      <PageHeader title="License 管理" />
      <div className="card">
        <h2>当前版本未启用 License 模块</h2>
        <p className="muted">
          License 商业化能力将在阶段 6 交付：厂商侧 Ed25519 离线签发 CLI 与签发台账（6.1），
          产品侧本地校验、试用与宽限期、席位门控（6.2）。届时本页提供许可导入、状态与席位占用视图。
        </p>
      </div>
    </div>
  );
}
