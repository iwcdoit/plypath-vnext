import { useEffect, useState, type FormEvent } from "react";
import { FolderOpen } from "lucide-react";
import { Button, Dialog, Field, Select } from "../../components/ui/primitives";
import { api, desktop, describeError, taskPath } from "../../lib/api";
import type { Detail, Discovery, Options, Profile, Project } from "../../lib/types";
import { ownerChange, ownerChoices, RunOptions, type Notify } from "../agent/RunOptions";

export function ProjectDialog({close,added}:{close:()=>void;added:(project:Project)=>void}) {
  const [path,setPath]=useState("");
  const [name,setName]=useState("");
  const [discovery,showDiscovery]=useState<Discovery|null>(null);
  const [selected,setSelected]=useState<string[]>([]);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const current=discovery?.repositories?.filter(repo=>!repo.error) || [];
  function changePath(value:string){setPath(value);showDiscovery(null);setError("");}
  useEffect(()=>{
    const listener=(event:Event)=>{
      const picked=(event as CustomEvent<{path?:string}>).detail?.path;
      if(typeof picked==="string")changePath(picked);
    };
    window.addEventListener("plypath:project-selected",listener);
    return ()=>window.removeEventListener("plypath:project-selected",listener);
  },[]);
  async function submit(event:FormEvent) {
    event.preventDefault();
    if(busy||!path.trim())return;
    setBusy(true);setError("");
    try {
      if(!discovery){
        const result=await api<Discovery>("/projects/discover",{path:path.trim()});
        if(result.kind==="collection"){
          showDiscovery(result);setSelected((result.repositories||[]).filter(repo=>!repo.error).map(repo=>repo.path));
          return;
        }
      }
      added(await api<Project>("/projects",{path:path.trim(),name:name.trim()||null,...(discovery?{repository_paths:selected}:{})}));
    }catch(failure){setError(describeError(failure));}
    finally{setBusy(false);}
  }
  return <Dialog title="添加项目" description="选择本地 Git 仓库，或包含多个仓库的文件夹。" onClose={close}
    footer={<><Button onClick={close}>取消</Button><Button variant="primary" form="add-project-form" type="submit" disabled={busy||!path.trim()||!!discovery&&!selected.length}>
      {busy?"正在检查":discovery?`添加 ${selected.length} 个仓库`:"添加项目"}</Button></>}>
    <form id="add-project-form" className="option-stack" onSubmit={event=>void submit(event)}>
      <label className="field">文件夹路径<input autoFocus className="text-input" required value={path} onChange={event=>changePath(event.target.value)} disabled={busy}/></label>
      {desktop() && <Button onClick={()=>desktop()?.postMessage({action:"chooseProject"})}><FolderOpen size={16}/>选择文件夹</Button>}
      <label className="field">项目名称<input className="text-input" value={name} onChange={event=>setName(event.target.value)} placeholder="可选，默认使用目录名"/></label>
      {discovery && <div className="option-stack">
        <label className="check-row"><input type="checkbox" checked={!!current.length&&selected.length===current.length}
          onChange={event=>setSelected(event.target.checked?current.map(repo=>repo.path):[])}/>选中可用仓库 · {current.length}</label>
        <div className="repository-options">{discovery.repositories?.map(repo=><label className="check-row" key={repo.path}>
          <input type="checkbox" disabled={!!repo.error} checked={selected.includes(repo.path)} onChange={event=>setSelected(event.target.checked?[...selected,repo.path]:selected.filter(value=>value!==repo.path))}/>
          <span>{repo.name}<small>{repo.error||repo.branch}</small></span></label>)}</div>
      </div>}
      {error && <p className="inline-error" role="alert">{error}</p>}
    </form>
  </Dialog>;
}

export function AppearanceDialog({theme,density,selectTheme,setDensity,close}:{
  theme:string;density:string;selectTheme:(value:string)=>void;setDensity:(value:"regular"|"compact")=>void;close:()=>void;
}) {
  return <Dialog title="界面设置" onClose={close} footer={<Button onClick={close}>完成</Button>}>
    <div className="option-stack">
      <Field label="外观"><Select label="外观" value={theme} onChange={selectTheme} items={[{value:"system",label:"跟随系统"},{value:"light",label:"浅色"},{value:"dark",label:"深色"}]}/></Field>
      <Field label="阅读密度"><Select label="阅读密度" value={density} onChange={value=>setDensity(value as "regular"|"compact")} items={[{value:"regular",label:"常规"},{value:"compact",label:"紧凑"}]}/></Field>
    </div>
  </Dialog>;
}

export function TaskPolicyDialog({detail,close,saved,notes}:{detail:Detail;close:()=>void;saved:()=>void;notes:()=>void}) {
  const {task,runs}=detail;
  const [budget,setBudget]=useState(task.max_runs);
  const [balance,setBalance]=useState(task.allow_account_balance);
  const [integration,setIntegration]=useState(task.require_integration);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  async function save(event:FormEvent) {
    event.preventDefault();setBusy(true);
    try {
      await api(taskPath(task.id)+"/policy",{max_runs:budget,allow_account_balance:balance,require_integration:integration,expected_policy_revision:task.policy_revision || 0},"PATCH");
      saved();
    }catch(failure){setError(describeError(failure));}
    finally{setBusy(false);}
  }
  return <Dialog title="任务设置" onClose={close} description="管理此任务的用量与结束条件。"
    footer={<Button variant="primary" form="task-settings-form" type="submit" disabled={busy}>保存设置</Button>}>
    <form id="task-settings-form" className="option-stack" onSubmit={event=>void save(event)}>
      <label className="field">任务调用上限<input className="text-input" type="number" min={Math.max(1,runs.length)} max={100} required value={budget} onChange={event=>setBudget(Number(event.target.value))}/></label>
      <small className="muted">已使用 {runs.length} 次运行，包括负责人和协作者。</small>
      <label className="check-row"><input type="checkbox" checked={balance} onChange={event=>setBalance(event.target.checked)}/>允许原生账号余额计费</label>
      <label className="check-row"><input type="checkbox" checked={integration} onChange={event=>setIntegration(event.target.checked)}/>结束任务前需完成本地合并</label>
      {task.status!=="completed" && <Button variant="ghost" onClick={notes}>补充整体目标与完成条件</Button>}
      {error&&<p role="alert" className="inline-error">{error}</p>}
    </form>
  </Dialog>;
}

export function ResumeDialog({detail,options,patch,profiles,notify,close,started,recovery}:{
  detail:Detail;options:Options;patch:Options;profiles:Profile[];notify:Notify;close:()=>void;started:()=>void;
  recovery?:"identity"|"quota";
}) {
  const {task,runs}=detail;
  const [changes,setChanges]=useState(patch);
  const [budget,setBudget]=useState(task.max_runs);
  const [balance,setBalance]=useState(task.allow_account_balance);
  const [fresh,setFresh]=useState(recovery==="identity");
  const [connection,chooseConnection]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  async function start(event:FormEvent) {
    event.preventDefault();
    if(busy || budget<=runs.length || (recovery&&!connection))return;
    setBusy(true);
    try {
      await api(taskPath(task.id)+"/resume",{request_id:crypto.randomUUID(),max_runs:budget,fresh_session:fresh,
        allow_account_balance:balance,execution_options:Object.keys(changes).length?changes:null});
      started();
    }catch(failure){setError(describeError(failure));}
    finally{setBusy(false);}
  }
  return <Dialog title={recovery?"选择账号并接续同一任务":"继续任务"} description={`已使用 ${runs.length} 次调用。本次继续将启动一次运行。`} onClose={close}
    footer={<><Button onClick={close}>取消</Button><Button variant="primary" form="resume-form" type="submit" disabled={busy || budget <= runs.length || (!!recovery&&!connection)}>开始接续</Button></>}>
    <form id="resume-form" className="option-stack" onSubmit={event=>void start(event)}>
      {recovery&&<Field label="负责人和账号连接" hint={recovery==="identity"?"接续将使用已保存的任务与 Git 工作区，并在选中的账号上开始新会话。":"可选择已配置的连接，或在额度恢复后继续使用同一账号。"}>
        <Select label="负责人和账号连接" value={connection} placeholder="请选择连接" disabled={busy}
          items={ownerChoices(profiles)} onChange={id=>{
            chooseConnection(id);
            setChanges(current=>({...current,...((current.owner_profile_id || options.owner_profile_id)===id?{}:ownerChange()),owner_profile_id:id,scope:"task"}));
          }}/>
      </Field>}
      {(!recovery||connection)&&<RunOptions profiles={profiles} options={{...options,...changes}} taskDefault={task.default_execution_options?.owner_profile_id || task.current_owner}
        ownerPinned={!!recovery} onChange={value=>setChanges({...changes,...value})} notify={notify} disabled={busy}/>}
      <label className="field">任务调用上限<input className="text-input" min={task.max_runs} max={100} type="number" required value={budget} onChange={event=>setBudget(Number(event.target.value))}/></label>
      {runs.length >= budget && <p className="warning-text">已达到任务调用上限，请在需要时手动调整。</p>}
      <label className="check-row"><input type="checkbox" checked={balance} onChange={event=>setBalance(event.target.checked)}/>允许原生账号余额计费</label>
      <label className="check-row"><input type="checkbox" checked={fresh} disabled={recovery==="identity"} onChange={event=>setFresh(event.target.checked)}/>从任务快照开始新会话</label>
      {error&&<p role="alert" className="inline-error">{error}</p>}
    </form>
  </Dialog>;
}
