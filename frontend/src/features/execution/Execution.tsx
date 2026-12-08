import { memo, useEffect, useMemo, useState } from "react";
import { Activity, ChevronDown, Terminal, ArrowUpRight, SlidersHorizontal } from "lucide-react";
import { MergePlan } from "./Integration";
import { RemotePushPlan } from "./RemotePush";
import { collectTools, describeTool, taskProgress } from "../../../../plypath/web/progress.js";
import { Button, Status } from "../../components/ui/primitives";
import { activeStates, duration, label, modelName, runName, selectedModel, time } from "../../lib/display";
import type { Action, Detail, Run, TaskEvent } from "../../lib/types";

export const RunProgress = memo(function RunProgress({detail, events, disconnected}: {detail:Detail; events:TaskEvent[]; disconnected:boolean}) {
  const [clock, setClock] = useState(Date.now);
  const active = detail.runs.some(run => activeStates.has(run.state));
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  if (!active && !disconnected) return null;
  const result = taskProgress({...detail,actions:detail.human_actions, deliveries:detail.deliverables, events},clock);
  return <details className="live-progress" data-tone={disconnected || result.quiet ? "wait" : undefined}>
    <summary><Activity size={15}/><span>{disconnected ? "后台暂时无响应" : result.title}</span>
      {active && <time>{duration(result.elapsed)}</time>}<ChevronDown size={13}/></summary>
    <div className="live-description"><p>{disconnected ? "当前显示上次取得的记录。正在尝试重新连接。" : result.description}</p>
      {result.lastAt && <small>最近活动 {time(result.lastAt)}</small>}</div>
  </details>;
});

export function ToolTrace({run, events, progress}: {run:Run; events:TaskEvent[]; progress:TaskEvent[]}) {
  const [snapshotSize, setSnapshotSize] = useState<number|null>(null);
  const [limit, setLimit] = useState(30);
  const tools = useMemo(() => collectTools(events, run.id), [events,run.id]);
  if (!tools.length && !progress.length) return null;
  const failures = tools.filter(tool => tool.state === "failed").length;
  const remaining = snapshotSize === null ? 0 : Math.max(0, tools.length - snapshotSize);
  const visible = snapshotSize === null ? [] : tools.slice(Math.max(0,snapshotSize-limit),snapshotSize).reverse();
  return <details className="tool-trace" onToggle={event => setSnapshotSize(event.currentTarget.open ? tools.length : null)}>
    <summary><Terminal size={15}/><strong>执行过程</strong><span>{tools.length} 次工具活动{progress.length ? ` · ${progress.length} 条进展`:""}</span>
      {failures > 0 && <span className="error-text">{failures} 次失败</span>}<ChevronDown className="disclosure-chevron" size={14}/></summary>
    {snapshotSize !== null && <div className="trace-body">
      {progress.length > 0 && <details className="sub-trace"><summary>查看此前进展</summary>
        {progress.map(event => <p key={event.seq} className="tool-progress">{event.payload.text}</p>)}</details>}
      {visible.map(tool => {
        const info = describeTool(tool.item);
        return <details className="tool-result" key={tool.id}>
          <summary><span><strong>{info.title}</strong><code>{info.detail}</code></span><span className={tool.state === "failed" ? "error-text":"muted"}>
            {tool.state === "running" ? activeStates.has(run.state) ? "等待返回" : "未收到结果" : tool.state === "failed" ? "失败" : "已返回"}<time>{time(tool.endedAt || tool.startedAt)}</time>
          </span></summary><pre>{JSON.stringify({request:tool.item,result:tool.result || null},null,2)}</pre>
        </details>;
      })}
      <div className="inline-actions">
        {snapshotSize > limit && <Button variant="ghost" onClick={() => setLimit(limit+30)}>再显示 30 条 · 共 {snapshotSize} 条</Button>}
        {remaining > 0 && <Button variant="ghost" onClick={() => setSnapshotSize(tools.length)}>查看 {remaining} 条新活动</Button>}
      </div>
    </div>}
  </details>;
}

export function Collaboration({detail, openRun, openDelivery}: {detail:Detail; openRun:(run:Run)=>void; openDelivery:(id:string)=>void}) {
  const [all, setAll] = useState(false);
  if (!detail.delegations.length) return null;
  const current = detail.delegations.filter(item => item.epoch === detail.task.epoch);
  const visible = all || !current.length ? detail.delegations : current;
  return <aside className="collaboration" aria-label="Agent 协作">
    <header><strong>Agent 协作</strong><span className="count">{visible.length}</span></header>
    {visible.map(item => {
      const run = detail.runs.find(candidate => candidate.id === item.worker_run_id);
      return <div className="worker" key={item.id}>
        <div className="worker-byline"><strong>{runName(run) !== "Agent" ? runName(run) : item.target_profile}</strong><Status value={item.state}/></div>
        {run && <small>{modelName(selectedModel(run),run.profile_snapshot)} · {item.request.workspace_mode === "read_only" ? "只读" : "独立工作区"}</small>}
        <p>{item.request.objective}</p>
        {item.disposition && <small>{label(item.disposition)} · {item.disposition_reason}</small>}
        <div className="inline-actions">
          {run && <Button variant="ghost" onClick={() => openRun(run)}>运行配置</Button>}
          {item.deliverable_id && <Button variant="ghost" onClick={() => openDelivery(item.deliverable_id!)}>查看成果 <ArrowUpRight size={12}/></Button>}
        </div>
      </div>;
    })}
    {current.length > 0 && current.length !== detail.delegations.length && <Button variant="ghost" onClick={() => setAll(!all)}>{all ? "仅看本轮" : "查看历史协作"}</Button>}
  </aside>;
}

export function HumanActions({actions, onAction, busy, onDeliver, refresh, openArtifact}: {
  actions: Action[]; onAction:(action:Action, selection:string)=>void; busy:boolean; onDeliver:(id?:string)=>void;
  refresh:()=>Promise<void>;openArtifact:(title:string,ref:string)=>void;
}) {
  if (!actions.length) return null;
  return <div className="human-actions" aria-label="需要处理的操作">{actions.map(action =>
    <article className="human-action" key={action.id}>
      <div className="human-heading"><Status value={action.state}/><strong>{action.kind === "runtime_permission"
        ? action.native_tool?.title || "原生 Agent 请求权限" : action.kind==="remote_push"?"远端推送":"本地合并"}</strong></div>
      {action.kind === "runtime_permission" ? <><pre className="permission-detail">{JSON.stringify(action.native_tool,null,2)}</pre><div className="inline-actions">{action.options?.map(option =>
        <Button key={option.optionId} disabled={busy || action.state !== "pending"} variant={option.kind === "allow_once" ? "primary" : "default"} onClick={() => onAction(action,option.optionId)}>{option.name}</Button>)}</div></> :
        action.kind==="remote_push"?<RemotePushPlan action={action} busy={busy} respond={onAction} openArtifact={openArtifact} refresh={refresh}/>:
        <MergePlan action={action} busy={busy} onAction={onAction} onDeliver={onDeliver} refresh={refresh} openArtifact={openArtifact}/>}
    </article>)}</div>;
}

export function ActivityLog({detail,events,openRun,openArtifact}:{
  detail:Detail;events:TaskEvent[];openRun:(run:Run)=>void;openArtifact:(title:string,ref:string)=>void;
}) {
  const [limit,setLimit] = useState(100);
  const [snapshotSize,setSnapshotSize] = useState<number|null>(null);
  function tokens(key:"input_tokens"|"output_tokens") {
    const known = detail.runs.filter(run => run.usage?.[key] != null);
    return !known.length ? <dd>未返回</dd> : <dd>{known.reduce((total,run) => total + (run.usage?.[key] || 0),0).toLocaleString()}
      {known.length < detail.runs.length && <small>已知 {known.length} / {detail.runs.length} 次</small>}</dd>;
  }
  return <section className="activity-log">
    <dl className="metrics"><div><dt>输入 Token</dt>{tokens("input_tokens")}</div><div><dt>输出 Token</dt>{tokens("output_tokens")}</div>
      <div><dt>首次完整交付运行</dt><dd>{detail.metrics.first_delivery_run_seconds == null ? "尚无" : duration(detail.metrics.first_delivery_run_seconds*1000)}</dd></div></dl>
    {detail.runs.map(run => <article className="run-row" key={run.id}>
      <header><strong>{runName(run)}</strong><Status value={run.state}/><span>第 {run.epoch} 轮 · {run.purpose === "owner" ? "负责人":"协作者"}</span></header>
      <p>{modelName(selectedModel(run),run.profile_snapshot)} · {time(run.started_at)} — {time(run.ended_at)} · {run.speed_mode === "fast" ? "Fast 已请求" : run.speed_mode === "standard" ? "普通" : "原生速度"}</p>
      {run.usage?.input_tokens != null && <p className="muted">输入 {run.usage.input_tokens.toLocaleString()} · 输出 {run.usage.output_tokens?.toLocaleString() ?? "未返回"} · 缓存 {run.usage.cache_read_tokens?.toLocaleString() ?? "未返回"} · {run.usage.reported_cost != null ? `${run.usage.reported_cost} ${run.usage.currency || ""}` : "未返回账单"}</p>}
      <div className="inline-actions"><Button variant="ghost" onClick={() => openRun(run)}><SlidersHorizontal size={13}/>运行配置</Button>
        {run.raw_events_ref && <Button variant="ghost" onClick={() => openArtifact("原始运行输出",run.raw_events_ref!)}>原始输出</Button>}</div>
    </article>)}
    <details className="raw-events" onToggle={event => setSnapshotSize(event.currentTarget.open ? events.length : null)}><summary>底层事件 · {events.length}</summary>
      {snapshotSize !== null && events.slice(Math.max(0,snapshotSize-limit),snapshotSize).reverse().map(event => <details key={event.seq} className="tool-result">
        <summary><span>{event.kind}</span><time>{time(event.ts)}</time></summary><pre>{JSON.stringify(event.payload,null,2)}</pre>
      </details>)}
      {snapshotSize !== null && <div className="inline-actions">
        {snapshotSize > limit && <Button variant="ghost" onClick={() => setLimit(limit+100)}>再显示 100 条</Button>}
        {events.length > snapshotSize && <Button variant="ghost" onClick={() => setSnapshotSize(events.length)}>查看 {events.length-snapshotSize} 条新事件</Button>}
      </div>}
    </details>
  </section>;
}
