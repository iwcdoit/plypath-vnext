import { useState } from "react";
import { ChevronDown, Compass } from "lucide-react";
import { Button, Dialog } from "../../components/ui/primitives";
import { api, ApiError, describeError, taskPath } from "../../lib/api";
import type { Detail, GoalRecord as Goal } from "../../lib/types";
import type { Inspect } from "../conversation/Conversation";
import { EvidenceLinks } from "../delivery/Delivery";

export function GoalRecord({detail,openDelivery,openArtifact,openNotes,openWorkspace}: {
  detail:Detail;openNotes:()=>void;openWorkspace:()=>void;
} & Pick<Inspect,"openDelivery"|"openArtifact">) {
  const { task, goal_state:goal } = detail;
  const systemic = ["systemic","thorough"].includes(task.current_execution_options?.priority || "");
  const pending = goal.pending_work.filter(item => item.state !== "resolved");
  if (!systemic && !goal.progress && !goal.user_notes && !goal.decisions.length && !pending.length && !goal.acceptance.length) return null;
  return <details className="goal-record">
    <summary><Compass size={16}/><strong>目标与进展</strong><span>{task.status === "completed" ? "已确认完成" :
      `${goal.acceptance.length} 条完成条件 · ${pending.length} 项未完`}</span><ChevronDown size={14} className="disclosure-chevron"/></summary>
    <div className="goal-detail">
      <div className="goal-history-stamp">
        <span>历史记录 · v{goal.revision}{goal.updated_at ? ` · ${new Date(goal.updated_at).toLocaleString("zh-CN",{hour12:false})}`:""}
          {goal.source==="agent_checkpoint"?" · Agent 保存":goal.source==="round_outcome"?" · 阶段交付":goal.source==="user_checkpoint"?" · 用户补充":""}</span>
        <Button variant="ghost" onClick={openWorkspace}>核对当前 Git</Button>
      </div>
      {goal.progress && <p className="goal-progress">{goal.progress}</p>}
      <p className="muted">版本相关的判断以记录时的代码为依据，可在工作区详情查看本机当前状态。</p>
      <dl className="fact-list">
        <div><dt>整体目标</dt><dd>{goal.objective}</dd></div>
        {goal.user_notes && <div><dt>用户补充</dt><dd>{goal.user_notes}</dd></div>}
        {goal.decisions.length > 0 && <div><dt>关键决策</dt><dd><ul>{goal.decisions.map((item,index) => <li key={index}>{item}</li>)}</ul></dd></div>}
        <div><dt>完成条件</dt><dd>{goal.acceptance.length ? <ul>{goal.acceptance.map(item => <li key={item.id}>
          {item.title}<EvidenceLinks item={item} detail={detail} openArtifact={openArtifact} openDelivery={openDelivery}/>
        </li>)}</ul> : <span className="muted">待记录</span>}</dd></div>
        {pending.length > 0 && <div><dt>未完事项</dt><dd><ul>{pending.map(item => <li key={item.id}>{item.title}{item.required ? "" : "（可选）"}</li>)}</ul></dd></div>}
        {goal.next_steps.length > 0 && <div><dt>下一步</dt><dd><ul>{goal.next_steps.map((item,index) => <li key={index}>{item}</li>)}</ul></dd></div>}
      </dl>
      <div className="inline-actions">{task.status !== "completed" && <Button variant="ghost" onClick={openNotes}>补充目标或遗漏</Button>}
        {goal.artifact_ref && <Button variant="ghost" onClick={() => openArtifact("任务目标记录",goal.artifact_ref!)}>查看保存记录 · v{goal.revision}</Button>}</div>
      {!!goal.history?.length&&<details className="compact-disclosure">
        <summary>历史检查点 · {goal.history.length}</summary>
        <div className="goal-history">{[...goal.history].reverse().map(item=><Button variant="ghost" key={item.revision}
          onClick={()=>openArtifact("历史目标记录",item.artifact_ref)}>v{item.revision} · 第 {item.epoch} 轮 · {new Date(item.created_at).toLocaleString("zh-CN",{hour12:false})}</Button>)}</div>
      </details>}
    </div>
  </details>;
}

export function NotesDialog({taskId,goal,close,onSaved}: {taskId:string;goal:Goal;close:()=>void;onSaved:()=>void}) {
  const [notes,setNotes] = useState(goal.user_notes || "");
  const [revision,setRevision] = useState(goal.revision);
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      await api(taskPath(taskId)+"/goal-state",{expected_revision:revision,user_notes:notes},"PATCH");
      onSaved();
    } catch (failure) {
      if (failure instanceof ApiError && failure.code === "checkpoint_conflict") {
        try {
          const latest = await api<Goal>(taskPath(taskId)+"/goal-state");
          setRevision(latest.revision);
          setError("目标记录已更新。草稿已保留，核对后再保存。");
        } catch (reload) { setError(describeError(reload)); }
      } else setError(describeError(failure));
    } finally { setBusy(false); }
  }
  return <Dialog title="补充任务目标" description="补充完成条件或遗漏。接续时会带给负责人。" onClose={close}
    footer={<Button variant="primary" disabled={busy} onClick={() => void save()}>保存补充</Button>}>
    <textarea className="text-input" aria-label="目标补充" rows={6} maxLength={10000} value={notes} onChange={event => setNotes(event.target.value)}/>
    {error && <p role="alert" className="error-text">{error}</p>}
  </Dialog>;
}
