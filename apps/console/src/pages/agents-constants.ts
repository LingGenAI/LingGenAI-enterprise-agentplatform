/** Shared constants for the roster page and its detail panels (W39). */

export const STATE_LABELS: Record<string, string> = {
  draft: "草稿",
  registered: "待审批",
  approved: "已审批",
  active: "运行中",
  suspended: "已暂停",
  retired: "已退役",
};

export const ACTION_LABELS: Record<string, string> = {
  registered: "提交审批",
  approved: "审批通过",
  active: "启用",
  suspended: "暂停",
  retired: "退役",
};

/** 与 control_plane/agents.py::TRANSITIONS 保持一致（后端仍是权威）。 */
export const TRANSITIONS: Record<string, string[]> = {
  draft: ["registered", "retired"],
  registered: ["approved", "retired"],
  approved: ["active", "retired"],
  active: ["suspended", "retired"],
  suspended: ["active", "retired"],
  retired: [],
};

