import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { ArrowUp, ChevronDown, Plus, SlidersHorizontal } from "lucide-react";
import { Button, Field, Select } from "../../components/ui/primitives";
import { api, describeError, taskPath } from "../../lib/api";
import { modelName, profileName } from "../../lib/display";
import type { NewTaskPreferences, Options, Profile, Project, Task, WorkMode } from "../../lib/types";
import { RunOptions, type Notify } from "../agent/RunOptions";
import { baseOptions, useStoredDraft } from "./drafts";
import { AttachmentStrip, useAttachments } from "./Attachments";

type Policy = { workspace_mode:WorkMode;max_runs:number;allow_account_balance:boolean;require_integration:boolean; };
const defaultPolicy:Policy={workspace_mode:"isolated_write", max_runs:3, allow_account_balance:false, require_integration:false};

function handleComposerKey(event:KeyboardEvent<HTMLTextAreaElement>, setText:(value:string)=>void) {
  if (event.key !== "Enter" || event.nativeEvent.isComposing || event.keyCode === 229) return;
  if (event.metaKey || event.ctrlKey) {
    event.preventDefault();
    const input = event.currentTarget;
    const start = input.selectionStart;
    const end = input.selectionEnd;
    setText(input.value.slice(0,start) + "\n" + input.value.slice(end));
    requestAnimationFrame(() => { input.selectionStart = input.selectionEnd = start + 1; });
  } else if (!event.shiftKey && !event.altKey) {
    event.preventDefault();
    event.currentTarget.form?.requestSubmit();
  }
}

export function NewTask({profiles,projects,projectId,setProject,defaultOwner,disabled,addProject,onCreated,notify,remembered,remember}:{
  profiles:Profile[];projects:Project[];projectId:string;setProject:(id:string)=>void;defaultOwner?:string;disabled:boolean;
  addProject:()=>void;onCreated:(task:Task)=>void;notify:Notify;
  remembered?:NewTaskPreferences;remember:(value:NewTaskPreferences)=>void;
}) {
  const [goal,setGoal,clearGoal]=useStoredDraft("plypath.newGoal","");
  const [patch,writePatch,clearPatch]=useStoredDraft<Options>("plypath.intent.new",{});
  const [policy,setPolicy]=useState<Policy>(()=>remembered?{workspace_mode:remembered.workspace_mode,max_runs:remembered.max_runs,allow_account_balance:remembered.allow_account_balance,require_integration:remembered.require_integration}:defaultPolicy);
  const options = {...baseOptions(undefined,defaultOwner),...remembered?.execution_options,...patch};
  const [busy,setBusy]=useState(false);
  const attached=useAttachments("new");
  const [error,setError]=useState("");
  const owner=profiles.find(p=>p.id===options.owner_profile_id);
  const wallet=owner?.adapter==="deepseek_harness" || owner?.capability?.account_mode==="native_wallet";
  const selected=projects.find(p=>p.id===projectId);
  function persist(nextOptions=options,nextPolicy=policy,nextProject=projectId) {
    remember({...nextPolicy,project_id:nextProject,execution_options:nextOptions});
  }
  function changePolicy(next:Policy){setPolicy(next);persist(options,next);}
  useEffect(()=>{if(projectId&&remembered?.project_id!==projectId)persist();},[projectId,remembered?.project_id]);
  async function submit(event:FormEvent) {
    event.preventDefault();
    if (busy || attached.busy || disabled || (!goal.trim()&&!attached.files.length) || !selected) return;
    setBusy(true);setError("");
    try {
      const task = await api<Task>("/tasks",{
        project_id:selected.id,goal:goal.trim()||"请查看并分析这些附件。",owner_profile_id:options.owner_profile_id || "auto",
        workspace_mode:policy.workspace_mode,max_runs:policy.max_runs,allow_account_balance:policy.allow_account_balance,require_integration:policy.require_integration,
        execution_options:options,request_id:crypto.randomUUID(),
        attachment_ids:attached.files.map(file=>file.id),
      });
      persist();attached.sent();clearGoal();clearPatch();onCreated(task);
    } catch (failure) { setError(describeError(failure)); }
    finally { setBusy(false); }
  }
  return <div className="new-task-view">
    <div className="new-task-heading"><h1>你想完成什么？</h1><p>描述要解决的问题，选择项目后开始。</p></div>
    <form onSubmit={event=>void submit(event)} aria-label="新建任务" onDrop={attached.drop} onDragOver={attached.drag}>
      <div className="composer new-composer">
        <textarea aria-label="工程目标" autoFocus value={goal} onPaste={attached.paste} onChange={event=>setGoal(event.target.value)} maxLength={30000}
          placeholder="例如，检查本次改动影响的模块，找出缺口并验证修复…"
          onKeyDown={event=>handleComposerKey(event,setGoal)}/>
        <AttachmentStrip files={attached.files} remove={attached.remove} disabled={busy||attached.busy}/>
        <div className="composer-bar">
          {attached.picker}
          <div className="new-project-controls">
            <Select label="任务项目" value={selected?.id || ""} placeholder="选择项目" onChange={id=>{setProject(id);persist(options,policy,id);}} disabled={!projects.length}
              items={projects.map(p=>({value:p.id,label:p.name}))}/>
            {!projects.length && <Button variant="ghost" onClick={addProject}><Plus size={15}/>添加项目</Button>}
          </div>
          <RunOptions profiles={profiles} options={options} onChange={value=>{
            const nextOptions = {...options,...value};
            let nextPolicy = policy;
            if (value.priority === "quick_triage" || value.priority === "investigate") {
              nextPolicy = {...policy, workspace_mode: "read_only"};
              setPolicy(nextPolicy);
            }
            writePatch({...patch,...value});
            persist(nextOptions, nextPolicy);
          }} notify={notify} disabled={busy || disabled}/>
          <Button variant="primary" type="submit" className="send-button" disabled={disabled||busy||attached.busy||(!goal.trim()&&!attached.files.length)||!selected}><ArrowUp size={16}/>开始任务</Button>
        </div>
      </div>
      <div className="new-task-meta">
        <details className="compact-disclosure new-policy" open={wallet&&!policy.allow_account_balance ? true : undefined}>
          <summary><SlidersHorizontal size={14}/><span>{policy.workspace_mode==="read_only" ? "只读分析":"独立工作区"} · 最多 {policy.max_runs} 次调用</span><ChevronDown size={13}/></summary>
          <div className="option-stack">
            <div className="option-grid">
              <Field label="工作范围"><Select label="工作范围" value={policy.workspace_mode} onChange={value=>changePolicy({...policy,workspace_mode:value as WorkMode})}
                items={[{value:"isolated_write",label:"独立工作区"},{value:"read_only",label:"只读分析"}]}/></Field>
              <label className="field">任务调用上限<input className="text-input" type="number" min={1} max={100} required value={policy.max_runs}
                onChange={event=>changePolicy({...policy,max_runs:Number(event.target.value)||1})}/></label>
            </div>
            <label className="check-row"><input type="checkbox" checked={policy.allow_account_balance} onChange={event=>changePolicy({...policy,allow_account_balance:event.target.checked})}/>允许原生账号余额计费</label>
            <label className="check-row"><input type="checkbox" checked={policy.require_integration} onChange={event=>changePolicy({...policy,require_integration:event.target.checked})}/>结束任务前需完成本地合并</label>
            {wallet&&!policy.allow_account_balance&&<small className="warning-text">此负责人需要任务余额授权。</small>}
          </div>
        </details>
        <span className="shortcut"><kbd>↵</kbd> 开始 · <kbd>⌘</kbd><kbd>↵</kbd> 换行</span>
      </div>
      {error&&<p className="inline-error" role="alert">{error}</p>}
      {attached.error&&<p className="inline-error" role="alert">{attached.error}</p>}
    </form>
  </div>;
}

export function FollowupComposer({task,profiles,patch,changeOptions,clearOptions,disabled,budgetExhausted,replacesRun,notify,onSent,focusRef}:{
  task:Task;profiles:Profile[];patch:Options;changeOptions:(options:Options)=>void;clearOptions:()=>void;disabled:boolean;
  budgetExhausted:boolean; replacesRun:boolean;
  notify:Notify;onSent:()=>void;focusRef?:(focus:()=>void)=>void;
}) {
  const [text,setText,clear]=useStoredDraft(`plypath.draft.${task.id}`,"");
  const [busy,setBusy]=useState(false);
  const attached=useAttachments("task:"+task.id);
  const [error,setError]=useState("");
  const input=useRef<HTMLTextAreaElement>(null);
  const actualText=useRef(text);actualText.current=text;
  focusRef?.(()=>{
    if(!actualText.current.trim())setText("继续推进未完事项，并核对现有实现和验证依据。");
    input.current?.focus();
  });
  const defaults=baseOptions(task);
  const options={...defaults,...patch};
  const owner=profiles.find(p=>p.id===options.owner_profile_id);
  async function submit(event:FormEvent) {
    event.preventDefault();
    if(disabled||budgetExhausted||busy||attached.busy||(!text.trim()&&!attached.files.length))return;
    setError("");setBusy(true);
    try {
      await api(taskPath(task.id)+"/messages",{text:text.trim()||"请结合这些附件继续处理。",execution_options:patch,request_id:crypto.randomUUID(),attachment_ids:attached.files.map(file=>file.id)});
      if(actualText.current===text)clear();
      attached.sent();clearOptions();onSent();
    } catch(failure) { setError(describeError(failure)); }
    finally { setBusy(false); }
  }
  return <form className="followup-form" aria-label="继续沟通" onSubmit={event=>void submit(event)} onDrop={attached.drop} onDragOver={attached.drag}>
    <div className="composer followup-composer">
      <textarea aria-label="补充要求" ref={input} maxLength={30000} value={text} onPaste={attached.paste} onChange={event=>setText(event.target.value)} placeholder="补充要求，或继续推进这项任务…"
        onKeyDown={event=>handleComposerKey(event,setText)}/>
      <AttachmentStrip files={attached.files} remove={attached.remove} disabled={busy||attached.busy}/>
      <div className="composer-bar">
        {attached.picker}
        <RunOptions profiles={profiles} options={options} taskDefault={defaults.owner_profile_id} onChange={value=>changeOptions({...patch,...value})} notify={notify} disabled={disabled||busy}/>
        <Button variant="primary" type="submit" className="send-button" disabled={disabled||budgetExhausted||busy||attached.busy||(!text.trim()&&!attached.files.length)}><ArrowUp size={16}/>发送</Button>
      </div>
    </div>
    <div className="composer-caption"><span>下一轮配置 · {profileName(owner,options.owner_profile_id)} · {modelName(options.model || owner?.model || owner?.capability?.native_model?.model,owner)} · {Object.keys(patch).length ? options.scope==="task"?"持续此任务":"仅本轮" : "沿用任务默认"}</span><span className="shortcut"><kbd>↵</kbd> 发送 · <kbd>⌘</kbd><kbd>↵</kbd> 换行</span></div>
    {replacesRun&&options.owner_profile_id!==task.current_owner&&<p className="muted composer-handoff">切换已留在草稿中。发送后，当前运行会停止并保存工作区，新负责人将在同一任务接续。</p>}
    {error&&<p className="inline-error" role="alert">{error}</p>}
    {attached.error&&<p className="inline-error" role="alert">{attached.error}</p>}
  </form>;
}
