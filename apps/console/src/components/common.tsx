import { Icon } from "./Icon";
import { Children, cloneElement, isValidElement, type ReactNode } from "react";

/** 通用小组件：保持各管理页一致的表单/表格/反馈形态。 */

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  );
}

const descriptions: Record<string, string> = {
  管理概览: "查看组织资源、授权情况和待办事项。",
  组织管理: "查看可访问的组织及其启用状态。",
  用户与团队: "为成员开通独立工作空间，分配角色或管理账号状态。",
  角色权限: "查看内置权限，按岗位创建自定义角色。",
  配额策略: "按组织、用户或角色限制用量。相同对象和周期的策略会被覆盖。",
  用量与账单: "按时间和统计维度查看调用明细，导出对账数据。",
  凭证池: "集中管理模型服务凭证。密钥加密保存，入库后仅显示末四位。",
  审批中心: "处理待办、跟踪我的申请，配置操作审批流程。",
  审计日志: "检索当前组织的操作记录，校验日志完整性。",
  设备管理: "查看当前账号已配对的设备。撤销访问后需重新配对。",
  个人接入: "为个人 agent 生成访问令牌（PAT），并可登记自己的模型账号密钥。",
  上下文服务: "注册企业知识源（RAGFlow / Dify / HTTP 检索）与 MCP 工具目录，按角色控制可见性，供个人 agent 调用。",
  预设模板: "把系统提示词、默认模型、技能、工具与配额引用打包成 Agent 预设，指派给团队或用户，用户按「本人绑定 → 所属团队 → 上级团队」继承生效预设。",
  技能包: "上传 Hermes 技能包 ZIP（SKILL.md + 脚本/参考文件）到组织技能库，版本化管理并绑定预设或用户，个人 agent 经 /api/me/skills 同步下发。",
  客户端版本: "登记桌面客户端发布版本，设置正式版 / 灰度比例 / 回滚与最低支持版本门禁，查看设备版本分布。",
  软件许可: "查看席位和有效期，导入 LingGen License Center 签发的离线许可。",
};

export function PageHeader({ title, actions }: { title: string; actions?: ReactNode }) {
  return (
    <div className="page-header">
      <div>
        <h1>{title}</h1>
        <p className="muted">{descriptions[title]}</p>
      </div>
      {actions ? <div className="actions">{actions}</div> : null}
    </div>
  );
}

export function ErrorNote({ message }: { message: string }) {
  if (!message) return null;
  return (
    <p className="error-text" role="alert">
      {message}
    </p>
  );
}

const statuses: Record<string, string> = {
  active: "已启用",
  approved: "已批准",
  pending: "待审批",
  disabled: "已禁用",
  revoked: "已撤销",
  expired: "已过期",
  rejected: "已驳回",
  executed: "已执行",
  cancelled: "已取消",
  canceled: "已取消",
};

export function StatusBadge({ status }: { status: string }) {
  const tone = ["active", "approved", "executed"].includes(status)
    ? "ok"
    : status === "pending"
      ? "pending"
      : "warn";
  return (
    <span className={`badge ${tone}`} title={status}>
      {statuses[status] ?? status}
    </span>
  );
}

interface TableProps {
  headers: string[];
  children: ReactNode;
  loading?: boolean;
  empty?: string;
}

export function DataTable({ headers, children, loading, empty = "暂无记录" }: TableProps) {
  const count = Children.count(children);
  return (
    <div className="table-wrap">
      <div className="scrollable" role="region" aria-label={`${headers[0]}列表`} tabIndex={0}>
        <table className="data">
          <thead>
            <tr>
              {headers.map((header) => (
                <th key={header} scope="col">
                  {header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Children.map(children, (row) => {
              if (!isValidElement<{ children: ReactNode }>(row) || row.type !== "tr") return row;
              // Keep the desktop and stacked mobile views on the same controls and values.
              const cells = Children.map(row.props.children, (cell, i) =>
                isValidElement<{ "data-label"?: string }>(cell) && cell.type === "td"
                  ? cloneElement(cell, { "data-label": headers[i] })
                  : cell,
              );
              return cloneElement(row, {}, cells);
            })}
          </tbody>
        </table>
      </div>
      {!count && (
        <div className={loading ? "empty loading" : "empty"} role="status">
          <Icon name={loading ? "refresh" : "empty"} />
          {loading ? "正在加载…" : empty}
        </div>
      )}
    </div>
  );
}
