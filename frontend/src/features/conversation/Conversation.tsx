import { memo, useMemo, useRef, useState } from "react";
import { ArrowDown, ChevronDown, CodeXml, FileDiff, Layers, SlidersHorizontal, UserRound } from "lucide-react";
import { groupTurns, visibleReply } from "../../../../plypath/web/ui/turns.js";
import { Button, Status } from "../../components/ui/primitives";
import { activeStates, duration, errorLabels, modelName, runName, selectedModel, time } from "../../lib/display";
import type { Delivery, Detail, Message, Run, TaskEvent } from "../../lib/types";
import { ToolTrace } from "../execution/Execution";
import { Markdown } from "./Markdown";
import { AttachmentStrip } from "../workspace/Attachments";

export type Inspect = {
  openRun:(run:Run)=>void; openArtifact:(title:string,ref:string)=>void; openDelivery:(id:string)=>void;
};
type Turn = ReturnType<typeof groupTurns>[number];

export const Conversation = memo(function Conversation({detail, events, openRun, openArtifact, openDelivery}: {
  detail:Detail; events:TaskEvent[];
} & Inspect) {
  const [disclosures, setDisclosures] = useState<Record<number, boolean>>({});
  const turns = useMemo(() => groupTurns({...detail, actions:detail.human_actions, deliveries:detail.deliverables}), [detail]);
  const replies = useRef(new Map<string, HTMLDivElement>());
  const eventsByRun = useMemo(() => {
    const grouped = new Map<string,TaskEvent[]>();
    for (const event of events) if (event.run_id) {
      const entry = grouped.get(event.run_id);
      if (entry) entry.push(event);
      else grouped.set(event.run_id,[event]);
    }
    return grouped;
  },[events]);
  const current = turns.find(turn => turn.current);
  const historical = turns.filter(turn => !turn.current);
  const historyOpen = historical.length > 0 && historical.every(turn => disclosures[turn.epoch]);
  function jumpToReply() {
    if (!current?.output) return;
    setDisclosures(previous => ({...previous,[current.epoch]:true}));
    requestAnimationFrame(() => {
      const node = replies.current.get(current.output.run_id);
      node?.focus({preventScroll:true});
      node?.scrollIntoView({block:"start"});
    });
  }
  return <section className="conversation" aria-label="任务对话">
    {(turns.length>1 || current?.output) && <div className="round-navigation">
      <span>{turns.length>1 ? `${turns.length} 轮对话` : ""}</span>
      <div className="inline-actions">
        {historical.length>0 && <Button variant="ghost" onClick={() => setDisclosures({...disclosures,...Object.fromEntries(historical.map(turn => [turn.epoch,!historyOpen]))})}>{historyOpen ? "收起历史轮次" : "展开历史轮次"}</Button>}
        {current?.output && <Button variant="ghost" onClick={jumpToReply}>查看本轮回复 <ArrowDown size={13}/></Button>}
      </div>
    </div>}
    {turns.map(turn => {
      const open = disclosures[turn.epoch] ?? turn.current;
      const summary = headline(turn);
      return <section className="turn" key={turn.epoch} data-epoch={turn.epoch}>
        <button className="round-heading" type="button" aria-expanded={open} onClick={() => setDisclosures({...disclosures,[turn.epoch]:!open})}>
          <strong>第 {String(turn.epoch).padStart(2,"0")} 轮</strong><span className="round-summary">{summary}</span>
          <Status value={turn.state}/><ChevronDown size={14} className={open ? "rotate" : undefined}/>
        </button>
        {open && <div className="turn-content">
          {turn.messages.map((message:Message) => <article className="message message-user" key={message.id}>
            <div className="message-head"><span className="avatar"><UserRound size={15}/></span><strong>{message.role === "user" ? "你" : message.role}</strong><time>{time(message.created_at)}</time></div>
            <div className="message-body user-copy">{message.text}</div>
            <div className="message-body"><AttachmentStrip files={(detail.attachments??[]).filter(file=>message.attachment_ids?.includes(file.id))}/></div>
          </article>)}
          {turn.owners.map((run:Run) => <div key={run.id} tabIndex={-1} className="reply-anchor" ref={node => {if(node) replies.current.set(run.id,node); else replies.current.delete(run.id);}}>
            <AgentReply run={run} events={eventsByRun.get(run.id) || []} delivery={detail.deliverables.find(item => item.run_id === run.id)}
              openRun={openRun} openArtifact={openArtifact} openDelivery={openDelivery}/>
          </div>)}
          {turn.current && !turn.owners.length && <p className="muted">{(() => {
            const reason = [...events].reverse().find(e => e.instruction_epoch === turn.epoch && e.kind === "continuation.blocked")?.payload.reason;
            return reason ? errorLabels[reason] || reason : "本轮要求已保存。";
          })()}</p>}
        </div>}
      </section>;
    })}
    {!turns.length && <div className="empty-state">正在准备任务记录</div>}
  </section>;
});

function headline(turn: Turn) {
  const first = turn.output?.summary?.trim().split("\n").find((line:string) => line.trim());
  return first?.replace(/^[#>\s]+/,"").replaceAll("**","").replaceAll("`","")
    || (turn.epoch > 1 ? "沿用任务上下文" : "任务开始");
}

function AgentReply({run,events,delivery,openRun,openArtifact,openDelivery}: Inspect & {run:Run;events:TaskEvent[];delivery?:Delivery}) {
  const reply = visibleReply(run,events,delivery);
  const elapsed = run.started_at && run.ended_at ? duration(Date.parse(run.ended_at)-Date.parse(run.started_at)) : "";
  const error = run.error ? errorLabels[run.error] || run.message || run.error : "";
  return <article className="message message-agent">
    <div className="message-head">
      <span className="avatar agent-avatar"><CodeXml size={16}/></span><strong>{runName(run)}</strong>
      <span className="message-meta">{modelName(selectedModel(run), run.profile_snapshot)} · 负责人</span>
      <time>{time(run.ended_at || run.started_at || run.queued_at)}</time>
    </div>
    <div className="message-body">
      {reply.text ? <Markdown text={reply.text}/> : activeStates.has(run.state) && <p className="muted">正在处理本轮要求…</p>}
      {error && <p className="run-error"><Status value="failed"/>{error}</p>}
      {delivery && <Outcome delivery={delivery} elapsed={elapsed} run={run} openRun={openRun} openArtifact={openArtifact} openDelivery={openDelivery}/>}
      <ToolTrace run={run} events={events} progress={reply.progress}/>
    </div>
  </article>;
}

function Outcome({delivery,elapsed,run,openDelivery,openArtifact,openRun}: Inspect & {delivery:Delivery;elapsed:string;run:Run}) {
  const openWork = delivery.outstanding_work?.filter(item => item.state !== "resolved") || [];
  const tests = delivery.verification.tests;
  const constraints = delivery.unresolved_constraints || [];
  return <section className="outcome-card" aria-label="本轮交付">
    <div className="outcome-header">
      <Status value={delivery.partial || openWork.length ? "partial" : "delivered"} text={delivery.partial || openWork.length ? "阶段成果已保存" : "本轮结果已保存"}/>
      <div className="outcome-meta"><span>{delivery.changed_files.length} 个文件</span><span>{tests === "passed" ? "验证通过" : tests === "not_run" ? "验证未运行" : `验证 · ${tests}`}</span>{elapsed && <time>{elapsed}</time>}</div>
    </div>
    {!!constraints.length && <p className="warning-text">尚有必须分工待完成</p>}
    {!!openWork.length && <ul className="outcome-pending">{openWork.map(item => <li key={item.id}>{item.title}</li>)}</ul>}
    <div className="inline-actions outcome-actions">
      <Button onClick={() => openDelivery(delivery.id)}><Layers size={14}/>本轮成果</Button>
      {delivery.changed_files.length > 0 && <Button onClick={() => openArtifact("版本改动",delivery.diff_ref)}><FileDiff size={14}/>查看 Diff</Button>}
      <Button variant="ghost" onClick={() => openArtifact("完整交付",delivery.summary_ref)}>完整交付</Button>
      <Button variant="ghost" onClick={() => openRun(run)}><SlidersHorizontal size={14}/>运行配置</Button>
    </div>
  </section>;
}
