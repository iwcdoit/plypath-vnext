import { useEffect, useState } from "react";
import { FileText, GitMerge, Layers } from "lucide-react";
import { Button, Dialog, Select, Status } from "../../components/ui/primitives";
import { api, artifactPath, describeError } from "../../lib/api";
import { label, modelName, priorities, runName, selectedModel, time } from "../../lib/display";
import type { Action, Criterion, Delivery, Detail, Run } from "../../lib/types";
import { Markdown } from "../conversation/Markdown";
import { DiffDialog } from "./DiffViewer";
import { DeliveryFiles } from "./DeliveryFiles";
import { RemotePushDialog } from "../execution/RemotePush";

export function EvidenceLinks({item, detail, openArtifact, openDelivery}: {
  item:Criterion;detail:Detail;openArtifact:(title:string,ref:string)=>void;openDelivery:(id:string)=>void;
}) {
  return <>{item.evidence_refs?.map(ref => {
    const evidence = detail.evidence.find(row => row.id === ref);
    if (evidence?.raw_output_ref) return <Button key={ref} variant="ghost" onClick={() => openArtifact("验证依据",evidence.raw_output_ref!)}>查看验证</Button>;
    if (detail.deliverables.some(row => row.id === ref)) return <Button key={ref} variant="ghost" onClick={() => openDelivery(ref)}>查看交付</Button>;
    return null;
  })}</>;
}

export function Deliveries({detail,openArtifact,openDelivery,integrate,busy,refresh,selectedId}: {
  detail:Detail;openArtifact:(title:string,ref:string)=>void;openDelivery:(id:string)=>void;integrate:(delivery:Delivery)=>void;busy:boolean;refresh:()=>Promise<void>;
  selectedId?:string;
}) {
  const [mergedReview,setMergedReview]=useState<Action|null>(null);
  const [checking,setChecking]=useState<Delivery|null>(null);
  const [command,setCommand]=useState("");
  const [kind,setKind]=useState<"tests"|"build">("tests");
  const [checkingBusy,setCheckingBusy]=useState(false);
  const [checkError,setCheckError]=useState("");
  const [pushing,setPushing]=useState<Delivery|null>(null);
  if (!detail.deliverables.length) return <div className="empty-state"><Layers size={24}/><h2>还没有交付物</h2><p>交付、Diff 和执行依据会显示在这里。</p></div>;
  const versions=[...detail.deliverables].reverse();
  const selected=versions.find(delivery=>delivery.id===(selectedId || detail.task.current_deliverable_id)) || versions[0];
  return <section className="deliveries" aria-label="交付列表">
    {versions.length>1&&<div className="delivery-picker"><Select label="交付版本" value={selected.id} onChange={openDelivery}
      items={versions.map(delivery=>({value:delivery.id,label:`第 ${delivery.epoch} 轮 · ${delivery.commit.slice(0,8)} · ${time(delivery.created_at)}`}))}/></div>}
    {[selected].map(delivery => {
      const current = detail.task.current_deliverable_id === delivery.id;
      const evidence = detail.evidence.filter(item => item.deliverable_id === delivery.id && item.kind !== "git_snapshot");
      const run=detail.runs.find(item=>item.id===delivery.run_id);
      const accepted=delivery.user_accepted_at || detail.task.completion?.deliverable_id === delivery.id;
      return <article className="delivery-panel" key={delivery.id} id={"delivery-"+delivery.id}>
        <header className="delivery-head"><div>
          <span className="eyebrow">{current ? "当前交付" : "历史交付"} · 第 {delivery.epoch} 轮</span>
          <h2>{delivery.partial ? "部分成果" : "交付版本"}</h2><div className="delivery-byline"><code>{delivery.commit.slice(0,12)}</code><time>{time(delivery.created_at)}</time></div>
        </div></header>
        <DeliveryFiles delivery={delivery}/>
        <h3>验证与验收</h3>
        <div className="delivery-validation">
          <div className="validation-row"><div><strong>Agent 执行记录</strong><small>Agent 的交付说明及原始运行输出。</small></div>
            <div className="inline-actions">
              <Button variant="ghost" onClick={()=>openArtifact("Agent 交付说明",delivery.summary_ref)}><FileText size={14}/>交付说明</Button>
              {run?.raw_events_ref&&<Button variant="ghost" onClick={()=>openArtifact("原始运行输出",run.raw_events_ref!)}>原始运行输出</Button>}
            </div>
          </div>
          <div className="validation-row"><div><strong>Plypath 独立验证</strong><small>验证结果绑定提交 {delivery.commit.slice(0,12)}。</small></div>
            <div className="inline-actions">
              <Status value={delivery.verification.tests || "not_run"} text={`测试${label(delivery.verification.tests || "not_run")}`}/>
              <Status value={delivery.verification.build || "not_run"} text={`构建${label(delivery.verification.build || "not_run")}`}/>
              <Button disabled={busy} onClick={()=>{setChecking(delivery);setCheckError("");}}>验证交付版本</Button>
            </div>
          </div>
          <div className="validation-row"><div><strong>用户验收</strong><small>以用户确认任务完成的记录为准。</small></div>
            <Status value={accepted?"approved":"pending"} text={accepted?"已验收":"尚未验收"}/>
          </div>
        </div>
        {delivery.goal_review && <details className="goal-review" open>
          <summary>交付核对 · 目标记录 v{delivery.goal_review.revision}</summary>
          <p>{delivery.goal_review.objective}</p>
          {delivery.goal_review.criteria.length ? <ul>{delivery.goal_review.criteria.map(item => <li key={item.id}>
            {item.title}<EvidenceLinks item={item} detail={detail} openArtifact={openArtifact} openDelivery={openDelivery}/>
          </li>)}</ul> : <p className="muted">尚未记录具体完成条件。可查看本轮交付和现有证据。</p>}
          {delivery.goal_review.decisions.length > 0 && <details><summary>关键决策</summary><ul>{delivery.goal_review.decisions.map((decision,i) => <li key={i}>{decision}</li>)}</ul></details>}
          {delivery.goal_review.checkpoint_ref && <Button variant="ghost" onClick={() => openArtifact("交付时的目标记录",delivery.goal_review!.checkpoint_ref!)}>查看目标快照</Button>}
        </details>}
        {detail.human_actions.filter(action=>action.deliverable_id===delivery.id&&action.state==="executed").map(action=><div key={action.id} className="integration-receipt">
          <strong><GitMerge size={14}/>{action.kind==="remote_push"?"已远端推送":"已本地合并"}</strong>
          <span>{action.kind==="remote_push"?`${action.repository} → ${action.remote}/${action.target_branch} · ${action.commit.slice(0,12)}`:
            action.repositories?.map(repo=>`${repo.name} → ${repo.target_branch}`).join(" · ")??action.target_branch}</span>
          {action.kind!=="remote_push"&&<div><span>合并结果验证</span><Status value={action.validation?.status??"not_run"}/>{action.validation&&<Button variant="ghost" onClick={()=>openArtifact("合并结果验证",action.validation!.raw_output_ref)}>查看输出</Button>}</div>}
          {action.kind==="remote_push"&&action.output_ref&&<Button variant="ghost" onClick={()=>openArtifact("推送输出",action.output_ref!)}>查看推送输出</Button>}
          <small>本地合并、远端推送与环境部署各自记录执行依据。</small>
          {action.preparation_id&&<Button onClick={()=>setMergedReview(action)}>查看合并结果</Button>}
        </div>)}
        {evidence.map(item => <div className="evidence-row" key={item.id}><div><strong>{item.command?.join(" ") || (item.kind === "git_snapshot" ? "Git 快照" : item.kind)}</strong>
          <small>{item.source === "local_process" ? "本地进程" : item.source} · {item.kind.startsWith("baseline") ? "基线" : "交付版本"} {item.project_commit?.slice(0,12)} · {label(item.state)}{item.exit_code != null ? ` · 退出码 ${item.exit_code}` : ""}</small></div>
          {item.raw_output_ref && <Button variant="ghost" onClick={() => openArtifact("执行证据",item.raw_output_ref!)}>查看输出</Button>}</div>)}
        <div className="inline-actions delivery-actions">
          {current&&!delivery.partial&&!!delivery.changed_files.length&&<Button variant="ghost" disabled={busy} onClick={()=>setPushing(delivery)}>远端推送</Button>}
          {current && !delivery.partial && !!delivery.changed_files.length && delivery.verification.integration !== "integrated" &&
            <Button disabled={busy} onClick={() => integrate(delivery)}><GitMerge size={14}/>检查本地合并</Button>}
        </div>
      </article>;
    })}
    {mergedReview&&<DiffDialog source={`/actions/${mergedReview.id}/prepared/${mergedReview.preparation_id}`} close={()=>setMergedReview(null)}/>}
    {pushing&&<RemotePushDialog delivery={pushing} onClose={()=>setPushing(null)} refresh={refresh} openArtifact={openArtifact}/>}
    {checking&&<Dialog title="验证交付版本" description={`验证提交 ${checking.commit.slice(0,12)}，结果将关联此版本。`} onClose={()=>{if(!checkingBusy)setChecking(null);}}
      footer={<Button variant="primary" disabled={checkingBusy||!command.trim()} onClick={()=>void (async()=>{
        setCheckingBusy(true);setCheckError("");
        try {await api(`/deliverables/${checking.id}/checks`,{command:["/bin/sh","-c",command],kind});await refresh();setChecking(null);}
        catch(error){setCheckError(describeError(error));}finally{setCheckingBusy(false);}
      })()}>{checkingBusy?"正在验证…":"运行验证"}</Button>}>
      <div className="option-stack"><label className="field">验证类型<select className="text-input" value={kind} onChange={event=>setKind(event.target.value as "tests"|"build")}><option value="tests">测试</option><option value="build">构建</option></select></label>
        <label className="field">验证命令<input className="text-input" value={command} onChange={event=>setCommand(event.target.value)} placeholder="例如 npm test"/></label>
        <p className="muted">命令在交付版本的隔离副本中运行。</p>{checkError&&<p className="inline-error" role="alert">{checkError}</p>}</div>
    </Dialog>}
  </section>;
}

export function ArtifactDialog({title,refPath,onClose,delivery}: {title:string;refPath:string;onClose:()=>void;delivery?:Delivery}) {
  return delivery&&refPath.endsWith(".diff")?<DiffDialog deliveryId={delivery.id} initialPath={title} close={onClose}/>:<TextArtifactDialog title={title} refPath={refPath} onClose={onClose}/>;
}
function TextArtifactDialog({title,refPath,onClose}: {title:string;refPath:string;onClose:()=>void}) {
  const [text,setText] = useState("");
  const [error,setError] = useState("");
  const [loading,setLoading] = useState(true);
  useEffect(() => {
    const abort = new AbortController();
    fetch(artifactPath(refPath), {signal:abort.signal}).then(response => {
      if (!response.ok) throw new Error("无法读取此产物");
      return response.text();
    }).then(setText).catch(failure => { if(!abort.signal.aborted) setError(describeError(failure)); })
      .finally(() => { if(!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  },[refPath]);
  return <Dialog title={title} onClose={onClose} className="artifact-dialog">
    {loading ? <p className="muted">正在读取…</p> : error ? <p className="error-text" role="alert">{error}</p> :
      refPath.endsWith(".md") ? <Markdown text={text}/> :
      refPath.endsWith(".diff") ? <pre className="diff" tabIndex={0} aria-label="Git Diff">{text.split("\n").map((line,index) => {
        const tone = line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ") ? "meta" : line.startsWith("+") ? "add" : line.startsWith("-") ? "remove" : line.startsWith("@@") ? "range" : "context";
        return <span className="diff-line" data-diff={tone} key={index}>{line || " "}</span>;
      })}</pre> : <pre tabIndex={0} className="plain-artifact">{text}</pre>}
  </Dialog>;
}

export function RunDialog({run,close}: {run:Run;close:()=>void}) {
  const entries = [
    [run.purpose === "owner" ? "负责人" : "协作者",runName(run)],
    ["账号",[run.account_snapshot?.name || "本机原生账号",run.account_snapshot?.status?.email].filter(Boolean).join(" · ")],
    ["模型",modelName(selectedModel(run),run.profile_snapshot)],
    ["推理强度",run.requested_reasoning_effort || run.profile_snapshot?.reasoning_effort || run.native_model_hint?.reasoningEffort || "沿用原生"],
    ["原生加速",run.effective_configuration?.service_tier || ({fast:"Fast 已请求",standard:"普通",native:"沿用原生"}[run.speed_mode || "native"])],
    ["工作范围",run.workspace_mode === "read_only" ? "只读" : "独立工作区"],
    ["会话",run.resume_mode === "native_session" ? "接续原生会话" : "基于任务上下文开启新会话"],
    ...(run.execution_options?.priority ? [["执行目标",priorities[run.execution_options.priority]]] : []),
    ...(run.execution_scope ? [["提交设置的生效范围",run.execution_scope==="task"?"持续此任务":"仅本轮"]] : []),
  ];
  return <Dialog title="运行配置" description="此运行启动时保存的设置" onClose={close}>
    <dl className="fact-list">{entries.map(([term,value]) => <div key={term}><dt>{term}</dt><dd>{value}</dd></div>)}</dl>
    {!run.effective_configuration?.model && <p className="muted">模型显示所请求的配置。原生尚未返回实际模型。</p>}
  </Dialog>;
}
