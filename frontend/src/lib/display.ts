import type { GoalRecord, Profile, Priority, Run, Task } from "./types";

export const activeStates = new Set(["queued", "starting", "running"]);
export const pendingActions = new Set(["pending", "executing", "needs_reconciliation", "needs_manual_resolution"]);
export const awaitingStates = new Set(["waiting_human", "waiting_user", "budget_exhausted", "stalled", "stage_saved", "pending", "blocked", "needs_reconciliation", "needs_manual_resolution", "work_remaining", "partial", "quota_blocked"]);
export const statusLabels: Record<string, string> = {
  open: "等待开始", queued: "排队中", starting: "正在启动", running: "正在执行",
  continuing: "正在安排接续",
  waiting_human: "等待确认", delivered: "本轮已交付", completed: "任务已结束", interrupted: "已中断",
  failed: "运行失败", cancelled: "已停止", cancelling: "正在停止", work_remaining: "本轮结束 · 待接续",
  partial: "部分完成", succeeded: "运行结束", returned: "结果已返回", consumed: "已处理",
  superseded: "已归档", pending: "待确认", executing: "执行中", executed: "已合并", integrated: "已集成",
  rejected: "已拒绝", adopted: "已采纳", partially_adopted: "部分采纳", approved: "已确认",
  passed: "通过", not_run: "未运行", not_requested: "未安排", observed: "已记录", unobserved: "未观测",
  blocked: "受阻", quota_blocked: "额度或速率受限", needs_reconciliation: "需核对结果",
  waiting_user: "等待用户处理", budget_exhausted: "任务预算已用尽", stalled: "接续暂停 · 暂无可确认进展",
  stage_saved: "阶段成果已保存",
  needs_manual_resolution: "需手动处理", unavailable: "不可用",
};
export const label = (value?: string) => value ? statusLabels[value] ?? value : "尚无";
export const hasPending = (goal?: GoalRecord) => goal?.pending_work.some(item => item.required && item.state !== "resolved") ?? false;
export const taskStatus = (task: Task) => task.continuation?.state === "evaluating" ? "continuing"
  : task.continuation && ["waiting_user","budget_exhausted","stalled"].includes(task.continuation.state) ? task.continuation.state
  : task.outcome_state === "partial" ? "partial"
  : task.status === "delivered" && hasPending(task.goal_state) ? "work_remaining" : task.status;
export const priorities: Record<Priority, string> = {
  quick_triage: "急查",
  fastest_reliable: "急查",
  investigate: "排查",
  balanced: "原生",
  exec_plan: "执行",
  systemic: "系统",
  thorough: "系统",
};
const standardProfiles: Record<string, string> = {
  "codex-local":"Codex", "claude-local":"Claude Code", "deepseek-local":"DeepSeek", "antigravity-local":"Antigravity", "gemini-local":"Gemini", "opencode-local":"OpenCode",
  "cursor-local":"Cursor", "qoder-local":"Qoder", auto:"自主选择",
};
export const profileName = (p?: Profile, id?: string) => p?.display_name || standardProfiles[id || p?.id || ""]
  || p?.connection_name || id || p?.id || "Agent";
export const runName = (run?: Run) => profileName(run?.profile_snapshot, run?.profile_id);
export const modelName = (id?: string | null, profile?: Profile) => profile?.model_catalog?.models.find(m => m.id === id)?.name || ({
  "gpt-6.1-terra": "GPT-6.1 Terra", "gpt-6.1-sol": "GPT-6.1 Sol",
}[id || ""] ?? id ?? "沿用原生");
export const selectedModel = (run: Run) => run.effective_configuration?.model || run.requested_model || run.profile_snapshot?.model || run.native_model_hint?.model;
export const time = (value?: string) => value ? new Date(value).toLocaleTimeString("zh-CN", {hour:"2-digit", minute:"2-digit"}) : "—";
export function duration(ms: number) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(seconds / 60);
  return minutes ? `${minutes} 分 ${seconds % 60} 秒` : `${seconds} 秒`;
}
export function taskTitle(goal: string) {
  return goal.trim().split("\n")[0].match(/^.{1,68}?[。！？]/u)?.[0] || [...goal.trim().split("\n")[0]].slice(0,82).join("");
}
export const errorLabels: Record<string, string> = {
  run_budget_exhausted:"已达到任务调用上限，可在任务设置调整",
  native_wallet_not_authorized:"请在任务设置允许原生账号余额计费",
  native_auth_required:"请在 Runtime 与账号完成原生登录",
  account_changed:"原生账号身份已变化，请选择连接并接续同一任务",
  account_unverified:"暂时无法核对账号身份，请检查连接后继续",
  transport_error:"原生请求传输失败，可检查网络后继续",
  network_error:"网络连接失败",
  service_restarted_process_not_reattachable:"服务重启，运行已中断",
  quota_exhausted:"订阅额度已用尽",
  protocol_not_verified:"原生 CLI 协议尚未验证",
  cli_not_found:"没有找到原生 CLI",
};
