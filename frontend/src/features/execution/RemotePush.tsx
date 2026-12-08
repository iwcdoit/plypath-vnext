import { useEffect, useState } from "react";
import { GitBranch, Upload } from "lucide-react";
import { Button, Dialog, Field, Select, Status } from "../../components/ui/primitives";
import { api, describeError } from "../../lib/api";
import type { Action, Delivery } from "../../lib/types";

type Target = {name:string;target_branch:string;delivery_commit:string;remotes:string[]};

export function RemotePushPlan({action,busy,respond,openArtifact,refresh}:{
  action:Action;busy:boolean;respond:(action:Action,selection:string)=>void;
  openArtifact:(title:string,ref:string)=>void;refresh:()=>Promise<void>;
}) {
  const [checking,setChecking]=useState(false);
  const [error,setError]=useState("");
  return <section className="remote-push-plan">
    <dl className="fact-list">
      <div><dt>仓库</dt><dd>{action.repository}</dd></div>
      <div><dt>远端目标</dt><dd><code>{action.remote}</code> → <code>{action.target_branch}</code><small className="git-path">{action.destination}</small></dd></div>
      <div><dt>将推送提交</dt><dd><code>{action.commit.slice(0,12)}</code></dd></div>
      <div><dt>远端采样</dt><dd>{action.remote_checked_at?new Date(action.remote_checked_at).toLocaleString("zh-CN",{hour12:false}):"尚无"} · <code>{action.expected_remote_head?.slice(0,12) || "新分支"}</code></dd></div>
    </dl>
    <p className="muted">此次确认会写入以上远端分支。推送结果单独记录，环境部署需另行执行。</p>
    <div className="inline-actions">
      {action.state==="pending"&&<>
        <Button variant="primary" disabled={busy} onClick={()=>respond(action,"approve")}><Upload size={14}/>确认远端推送</Button>
        <Button disabled={busy} onClick={()=>respond(action,"reject")}>暂不推送</Button>
      </>}
      {action.state==="needs_reconciliation"&&<Button disabled={busy||checking} onClick={()=>void (async()=>{
        setChecking(true);setError("");
        try{await api("/actions/"+action.id+"/check-remote",{});await refresh();}
        catch(failure){setError(describeError(failure));}finally{setChecking(false);}
      })()}>核对远端结果</Button>}
      {action.output_ref&&<Button variant="ghost" onClick={()=>openArtifact("远端推送输出",action.output_ref!)}>查看推送输出</Button>}
    </div>
    {error&&<p role="alert" className="inline-error">{error}</p>}
  </section>;
}

export function RemotePushDialog({delivery,onClose,refresh,openArtifact}:{
  delivery:Delivery;onClose:()=>void;refresh:()=>Promise<void>;openArtifact:(title:string,ref:string)=>void;
}) {
  const [targets,setTargets]=useState<Target[]>([]);
  const [repository,setRepository]=useState("");
  const [remote,setRemote]=useState("");
  const [action,setAction]=useState<Action|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const selected=targets.find(row=>row.name===repository) || targets[0];
  useEffect(()=>{
    let current=true;
    void api<Target[]>(`/deliverables/${delivery.id}/push-targets`).then(value=>{
      if(current){setTargets(value);setRemote(value[0]?.remotes[0] || "");}
    }).catch(failure=>{if(current)setError(describeError(failure));});
    return()=>{current=false;};
  },[delivery.id]);
  async function prepare() {
    if(!selected||!remote)return;
    setBusy(true);setError("");
    try{
      setAction(await api<Action>(`/deliverables/${delivery.id}/push-action`,{repository:selected.name,remote}));
      await refresh();
    }catch(failure){setError(describeError(failure));}
    finally{setBusy(false);}
  }
  function respond(value:Action,selection:string) {
    setBusy(true);setError("");
    void api<Action>("/actions/"+value.id+"/respond",{approve:selection==="approve",expected_commit:value.commit})
      .then(async result=>{setAction(result);await refresh();})
      .catch(failure=>setError(describeError(failure))).finally(()=>setBusy(false));
  }
  return <Dialog title="远端推送" description="先核对实际远端，再确认要写入的分支与提交。" onClose={()=>{if(!busy)onClose();}}>
    {action?<><Status value={action.state} text={action.state==="executed"?"远端推送已确认":action.state==="rejected"?"本次未推送":undefined}/>
      <RemotePushPlan action={action} busy={busy} respond={respond} openArtifact={openArtifact} refresh={refresh}/></>:
      <div className="option-stack">
        <Field label="仓库"><Select label="推送仓库" value={selected?.name || ""} items={targets.map(row=>({value:row.name,label:row.name}))}
          onChange={name=>{setRepository(name);setRemote(targets.find(row=>row.name===name)?.remotes[0] || "");}}/></Field>
        <Field label="远端"><Select label="推送远端" value={remote} items={selected?.remotes.map(name=>({value:name,label:name})) || []} onChange={setRemote}/></Field>
        {selected&&<p className="muted"><GitBranch size={13}/> 目标分支 · {selected.target_branch}</p>}
        <Button disabled={busy||!selected||!remote} onClick={()=>void prepare()}>{busy?"正在核对远端…":"核对推送目标"}</Button>
        {selected&&!selected.remotes.length&&<p className="muted">此仓库尚未配置 Git 远端。</p>}
      </div>}
    {error&&<p className="inline-error" role="alert">{error}</p>}
  </Dialog>;
}
