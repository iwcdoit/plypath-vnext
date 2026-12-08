import { useEffect, useState } from "react";
import { Check, FileWarning, GitMerge, RefreshCw, TestTube2 } from "lucide-react";
import { Button, Dialog, Select, Status } from "../../components/ui/primitives";
import { api, describeError } from "../../lib/api";
import type { Action, Repository } from "../../lib/types";
import { DiffDialog } from "../delivery/DiffViewer";

type Target={name:string;target_branch:string;branches:string[]};
type Conflict={path:string;target:{text:string|null;exists:boolean};delivery:{text:string|null;exists:boolean};base:{text:string|null};result:string|null;editable:boolean;preparation_id:string};
type Props={action:Action;busy:boolean;onAction:(action:Action,selection:string)=>void;refresh:()=>Promise<void>;onDeliver:(id?:string)=>void;openArtifact:(title:string,ref:string)=>void};
const mergeLabels:Record<string,string>={fast_forward:"可以直接合并",merged:"已自动准备三方合并",already_integrated:"此交付已在目标分支",conflict:"需要处理内容冲突",blocked:"需要重新检查"};

export function MergePlan({action,busy,onAction,refresh,onDeliver,openArtifact}:Props){
  const [targets,setTargets]=useState<Target[]>([]),[working,setWorking]=useState(false),[error,setError]=useState("");
  const [conflict,setConflict]=useState<{repository:string;file_id:number}|null>(null),[diff,setDiff]=useState(false),[verify,setVerify]=useState(false);
  const [command,setCommand]=useState(action.validation?.command.slice(0,2).join(" ")==="/bin/sh -c"?action.validation.command[2]:action.validation?.command.join(" ")??"");
  const path="/actions/"+encodeURIComponent(action.id);
  const members:Repository[]=action.repositories??[{name:"",path:"",target_branch:action.target_branch,commit:action.commit,prepared_commit:action.prepared_commit,merge_state:action.merge_state,conflict_files:action.conflict_files,preparation_path:action.preparation_path}];
  useEffect(()=>{let current=true;void api<Target[]>(path+"/targets").then(value=>{if(current)setTargets(value);}).catch(failure=>{if(current)setError(describeError(failure));});return()=>{current=false;};},[path,action.preparation_id]);
  async function run(operation:()=>Promise<unknown>){if(working||busy)return;setWorking(true);setError("");try{await operation();await refresh();}catch(failure){setError(describeError(failure));}finally{setWorking(false);}}
  const disabled=busy||working;
  const ready=action.state==="pending"&&!!action.preparation_id;
  return <>
    <p className="merge-intro">选择接收交付的本地分支。验证、合并和整个任务的完成分别记录。</p>
    <div className="merge-repositories">{members.map(member=><div className="merge-repository" key={member.name}>
      <header><strong>{member.name||"项目仓库"}</strong><span>{member.changed_files?.length?`${member.changed_files.length} 个改动文件`:"当前交付"}</span></header>
      <div className="merge-destination"><code>{member.commit?.slice(0,8)}</code><span>合并到</span><Select label={`${member.name||"项目仓库"} 目标分支`} value={member.target_branch??""}
        items={(targets.find(t=>t.name===member.name)?.branches??[member.target_branch??""]).filter(Boolean).map(value=>({value,label:value}))} disabled={disabled||member.state==="integrated"}
        onChange={branch=>void run(()=>api(path+"/prepare",{expected_commit:action.commit,targets:{[member.name]:branch}}))}/></div>
      <small className={member.merge_state==="conflict"?"warning-text":"muted"}>{mergeLabels[member.merge_state??""]??"等待检查目标分支"}{member.message?` · ${member.message}`:""}</small>
      {member.conflict_files?.map((file,i)=><Button variant="ghost" className="conflict-file" key={file} disabled={disabled} onClick={()=>setConflict({repository:member.name,file_id:i})}><FileWarning size={14}/><span>{file}</span>处理冲突</Button>)}
      {member.preparation_path&&<details className="merge-location"><summary>独立合并工作区</summary><code>{member.preparation_path}</code></details>}
    </div>)}</div>
    {action.message&&<p className="muted">{action.message}</p>}
    <div className="merge-verification"><div><TestTube2 size={15}/><strong>合并结果验证</strong><Status value={action.validation?.status??"not_run"}/></div>
      <p>验证针对准备好的合并版本；本地合并不会部署或推送到远端。</p>
      {action.validation&&<Button variant="ghost" onClick={()=>openArtifact("合并结果验证",action.validation!.raw_output_ref)}>查看验证输出</Button>}
    </div>
    {error&&<p className="inline-error" role="alert">{error}</p>}
    <div className="inline-actions merge-actions">
      <Button variant="ghost" disabled={disabled} onClick={()=>void run(()=>api(path+"/prepare",{expected_commit:action.commit}))}><RefreshCw size={14}/>重新检查</Button>
      <Button disabled={disabled||!ready} onClick={()=>setDiff(true)}>核对合并结果</Button>
      <Button disabled={disabled||!ready} onClick={()=>setVerify(true)}><TestTube2 size={14}/>运行验证</Button>
      <Button variant="ghost" onClick={()=>onDeliver(action.deliverable_id)}>查看交付物</Button>
    </div>
    <div className="inline-actions merge-confirm">
      <Button variant="primary" disabled={disabled||!ready} onClick={()=>onAction(action,"approve")}><GitMerge size={14}/>确认本地合并</Button>
      {action.state==="pending"&&<Button disabled={disabled} onClick={()=>onAction(action,"reject")}>暂不合并</Button>}
      {!ready&&<small className="muted">处理冲突或重新检查后，即可确认合并。</small>}
    </div>
    {diff&&<DiffDialog source={path+"/prepared/"+action.preparation_id} close={()=>setDiff(false)}/>}
    {conflict&&<ConflictDialog action={action} repository={conflict.repository} fileId={conflict.file_id} close={()=>setConflict(null)} refresh={refresh}/>}
    {verify&&<Dialog title="验证合并结果" description="在临时副本中执行命令，结果绑定本次合并版本。" onClose={()=>{if(!working)setVerify(false);}} footer={<Button variant="primary" disabled={disabled||!command.trim()} onClick={()=>void run(async()=>{await api(path+"/checks",{command:["/bin/sh","-c",command],kind:"tests",timeout:120});setVerify(false);})}><TestTube2 size={15}/>{working?"正在验证…":"执行验证"}</Button>}>
      <label className="field">验证命令<input className="text-input" value={command} onChange={e=>setCommand(e.target.value)} placeholder="例如 npm test，或项目适用的构建、测试命令" autoFocus disabled={working}/></label>
      <p className="muted">项目已配置的测试仍由原生 Agent 自主执行。此处用于补充核对合并结果，运行环境不访问网络及本机账号配置。</p>
      {error&&<p role="alert" className="inline-error">{error}</p>}
    </Dialog>}
  </>;
}

function ConflictDialog({action,repository,fileId,close,refresh}:{action:Action;repository:string;fileId:number;close:()=>void;refresh:()=>Promise<void>}){
  const [value,setValue]=useState<Conflict|null>(null),[text,setText]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const path="/actions/"+encodeURIComponent(action.id)+"/conflict";
  useEffect(()=>{let current=true;void api<Conflict>(`${path}?repository=${encodeURIComponent(repository)}&file_id=${fileId}`).then(data=>{if(current){setValue(data);setText(data.result??"");}}).catch(failure=>{if(current)setError(describeError(failure));});return()=>{current=false;};},[path,repository,fileId]);
  async function save(choice?:"target"|"delivery"){
    if(!value||busy)return;setBusy(true);setError("");
    try{await api(path,{repository,file_id:fileId,preparation_id:value.preparation_id,...(choice?{choice}:{content:text})});await refresh();close();}
    catch(failure){setError(describeError(failure));}finally{setBusy(false);}
  }
  return <Dialog title="处理合并冲突" description={value?.path??"正在读取冲突文件…"} onClose={()=>{if(!busy)close();}} className="conflict-dialog"
    footer={<><Button disabled={busy} onClick={close}>取消</Button><Button variant="primary" disabled={busy||!value?.editable} onClick={()=>void save()}><Check size={15}/>保存此文件的合并结果</Button></>}>
    {error&&<p role="alert" className="inline-error">{error}</p>}
    {value&&<><div className="conflict-sides">{(["target","delivery"] as const).map(side=><section key={side}><header><strong>{side==="target"?"目标分支版本":"交付版本"}</strong><Button disabled={busy} onClick={()=>void save(side)}>{value[side].exists?"完整采用此版本":"采用此侧的文件删除"}</Button></header><pre>{value[side].text??"非文本文件"}</pre></section>)}</div>
      <details className="conflict-base"><summary>查看共同基线</summary><pre>{value.base.text??"无文本基线"}</pre></details>
      {value.editable?<label className="field">合并结果 · 编辑并移除冲突标记<textarea className="conflict-result" aria-label="合并结果" value={text} onChange={e=>setText(e.target.value)} spellCheck={false}/></label>:<p className="muted">此文件无法直接编辑。请选择完整版本，或在独立合并工作区中处理。</p>}
      <p className="muted">保存仅更新独立合并副本。返回后可核对 Diff、执行验证，再确认合并到目标分支。</p>
    </>}
  </Dialog>;
}
