import { useEffect, useState, type FormEvent } from "react";
import { ArrowLeft, ArrowUpRight, Plus, RefreshCw } from "lucide-react";
import { Button, Dialog, Field, Select } from "../../components/ui/primitives";
import { api, describeError } from "../../lib/api";
import { modelName,profileName } from "../../lib/display";
import type { Connection, Preferences, Profile, Runtime } from "../../lib/types";
import type { Notify } from "../agent/RunOptions";

type RuntimeRow = Runtime & { isolation?:string; docs?:string; executables?:string[] };
type Page = { kind:"list" } | { kind:"connection"; value?:Connection } | { kind:"profile"; value?:Profile };

export function RuntimeSettings({profiles,refreshProfiles,notify,close}:{profiles:Profile[];refreshProfiles:()=>Promise<void>;notify:Notify;close:()=>void}) {
  const [runtimes,setRuntimes]=useState<RuntimeRow[]>([]);
  const [connections,setConnections]=useState<Connection[]>([]);
  const [preferences,setPreferences]=useState<Preferences>({});
  const [selected,selectRuntime]=useState("codex_cli");
  const [page,setPage]=useState<Page>({kind:"list"});
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [loginUrls,setLoginUrls]=useState<Record<string,string>>({});
  const runtime=runtimes.find(item=>item.id===selected);
  const scoped=connections.filter(item=>item.runtime_id===selected);
  const agents=profiles.filter(item=>item.adapter===selected);
  async function load() {
    const [nextRuntimes,nextConnections,nextPreferences]=await Promise.all([api<RuntimeRow[]>("/runtimes"),api<Connection[]>("/connections"),api<Preferences>("/workspace/preferences")]);
    setRuntimes(nextRuntimes);setConnections(nextConnections);setPreferences(nextPreferences);
  }
  useEffect(()=>{void load().catch(failure=>setError(describeError(failure)));},[]);
  const loggingIn=Object.keys(loginUrls).length > 0;
  useEffect(()=>{
    if(!loggingIn)return;
    const timer=window.setInterval(()=>void api<Connection[]>("/connections").then(rows=>{
      setConnections(rows);
      setLoginUrls(current=>Object.fromEntries(Object.entries(current).filter(([id])=>rows.find(row=>row.id===id)?.native_login?.state==="awaiting_native_login")));
    }).catch(()=>{}),2500);
    return ()=>window.clearInterval(timer);
  },[loggingIn,loginUrls]);
  function run(action:()=>Promise<unknown>,success?:string) {
    setBusy(true);setError("");
    void (async()=>{
      try{await action();await Promise.all([load(),refreshProfiles()]);if(success)notify(success);}
      catch(failure){setError(describeError(failure));}
      finally{setBusy(false);}
    })();
  }
  const toList=()=>{setPage({kind:"list"});setError("");};
  const title=page.kind==="list"?"Runtime 与账号":page.kind==="profile"?"Agent 配置":page.value?"编辑账号连接":"连接另一个账号";
  return <Dialog title={title} onClose={close} className="runtime-dialog">
    {page.kind!=="list" && <Button variant="ghost" className="settings-back" onClick={toList}><ArrowLeft size={15}/>返回 Runtime 与账号</Button>}
    {error&&<p className="inline-error" role="alert">{error}</p>}
    {page.kind==="connection" ? <ConnectionForm key={page.value?.id||selected} connection={page.value} runtime={selected} busy={busy} submit={value=>run(async()=>{
      if(page.value)await api("/connections/"+page.value.id,{name:value.name,billing_mode:value.billing_mode},"PATCH");
      else await api("/connections",{...value,id:"account-"+crypto.randomUUID().slice(0,10),runtime_id:selected});
      toList();
    },"连接设置已保存")}/> :
    page.kind==="profile" ? <ProfileForm key={page.value?.id||selected} profile={page.value} runtime={runtime!} connections={scoped} busy={busy}
      submit={value=>run(async()=>{await api("/agents/"+value.id,value,"PUT");toList();},"Agent 配置已保存")}/> :
    <div className="runtime-settings">
      <nav className="runtime-nav" aria-label="Runtime 列表">
        {runtimes.map(item=><Button variant="ghost" key={item.id} aria-pressed={selected===item.id} onClick={()=>selectRuntime(item.id)}>
          <span>{item.name}</span><small>{item.installed?"已安装":"未发现 CLI"}</small></Button>)}
      </nav>
      <div className="runtime-content">
        <div className="runtime-top"><div><h3>{runtime?.name||"正在读取 Runtime"}</h3><p>{runtime?.installed?runtime.executable:"尚未发现本地 CLI"}</p></div>
          <Button disabled={busy} onClick={()=>run(()=>api("/runtimes/discover",{}),"本机 Runtime 已更新")}><RefreshCw size={14}/>发现本机 Runtime</Button></div>
        {runtime?.docs&&<a className="source-link" href={runtime.docs} target="_blank" rel="noreferrer">原生文档 <ArrowUpRight size={13}/></a>}
        <div className="settings-section-title"><strong>账号连接</strong>
          {runtime?.isolation==="native_directory"&&<Button variant="ghost" onClick={()=>setPage({kind:"connection"})}><Plus size={14}/>连接另一个账号</Button>}</div>
        {scoped.map(connection=>{
          const path="/connections/"+encodeURIComponent(connection.id);
          const login=connection.native_login;
          return <article className="settings-row" key={connection.id}>
            <div className="settings-row-head"><strong>{connection.name}</strong><span>{!connection.enabled?"已停用":connection.status?.authenticated==="yes"?"已登录":connection.status?.authenticated==="no"?"需要登录":"状态未读取"}</span></div>
            <p>{[connection.status?.email,connection.status?.plan,connection.mode==="native"?"本机原生配置":"独立原生目录"].filter(Boolean).join(" · ")}</p>
            {Object.entries(connection.status?.limits||{}).map(([key,value])=><div className="limit" key={key}>
              <progress aria-label={value.windowDurationMins?`${value.windowDurationMins} 分钟窗口`:"已用配额"} max={100} value={value.usedPercent}/><small>{value.usedPercent??"未知"}%</small></div>)}
            {loginUrls[connection.id]&&<p className="muted">请在浏览器完成登录。<a href={loginUrls[connection.id]} target="_blank" rel="noreferrer">打开原生登录</a></p>}
            {login&&<p className="muted">{login.message||login.state} {login.user_code&&<code>{login.user_code}</code>} {login.login_url&&<a href={login.login_url} target="_blank" rel="noreferrer">打开原生登录</a>}</p>}
            <div className="inline-actions">
              <Button variant="ghost" disabled={busy} onClick={()=>run(()=>api(path+"/refresh",{}))}>刷新状态</Button>
              <Button variant="ghost" disabled={busy} onClick={()=>run(async()=>{const result=await api<{auth_url?:string}>(path+"/login",{});if(result.auth_url){setLoginUrls(current=>({...current,[connection.id]:result.auth_url!}));window.open(result.auth_url,"_blank","noopener,noreferrer");}})}>原生登录</Button>
              {loginUrls[connection.id]&&<Button variant="ghost" disabled={busy} onClick={()=>run(async()=>{await api(path+"/login/cancel",{});setLoginUrls(current=>Object.fromEntries(Object.entries(current).filter(([id])=>id!==connection.id)));})}>取消登录</Button>}
              <Button variant="ghost" onClick={()=>setPage({kind:"connection",value:connection})}>编辑连接</Button>
              <Button variant="ghost" disabled={busy} onClick={()=>run(()=>api(path,{enabled:!connection.enabled},"PATCH"))}>{connection.enabled?"停用":"启用"}</Button>
            </div>
          </article>;
        })}
        <div className="settings-section-title"><strong>Agent 配置</strong>{runtime&&scoped.length>0&&<Button variant="ghost" onClick={()=>setPage({kind:"profile"})}><Plus size={14}/>添加配置</Button>}</div>
        {agents.map(profile=><article className="settings-row" key={profile.id}>
          <div className="settings-row-head"><strong>{profileName(profile)}</strong><span>{preferences.default_owner_profile_id===profile.id?"默认负责人":profile.enabled?"已启用":"已停用"}</span></div>
          <p>{modelName(profile.model||profile.capability?.native_model?.model,profile)}{profile.reasoning_effort?` · ${profile.reasoning_effort}`:""}</p>
          <div className="inline-actions">
            <Button variant="ghost" disabled={busy} onClick={()=>run(()=>api("/agents/"+profile.id+"/probe",{}),"原生环境检查完成")}>检查 CLI</Button>
            <Button variant="ghost" disabled={busy} onClick={()=>run(()=>api("/workspace/preferences",{default_owner_profile_id:profile.id},"PUT"),"已设为默认负责人")}>设为默认负责人</Button>
            <Button variant="ghost" onClick={()=>setPage({kind:"profile",value:profile})}>编辑配置</Button>
          </div>
        </article>)}
      </div>
    </div>}
  </Dialog>;
}

type ConnectionInput={name:string;mode:string;config_dir:string|null;billing_mode:string};
function ConnectionForm({connection,runtime,busy,submit}:{connection?:Connection;runtime:string;busy:boolean;submit:(value:ConnectionInput)=>void}) {
  const [name,setName]=useState(connection?.name||"");
  const [mode,setMode]=useState("isolated");
  const [path,setPath]=useState("");
  const [billing,setBilling]=useState(connection?.billing_mode||"unknown");
  return <form className="option-stack" onSubmit={event=>{event.preventDefault();submit({name:name.trim(),mode,config_dir:path.trim()||null,billing_mode:billing});}}>
    <label className="field">连接名称<input className="text-input" required maxLength={100} value={name} onChange={event=>setName(event.target.value)}/></label>
    {!connection&&<Field label="连接方式"><Select label="连接方式" value={mode} onChange={setMode} items={[{value:"isolated",label:"新建独立原生目录"},{value:"external",label:"连接已有原生配置目录"}]}/></Field>}
    {mode==="external"&&<label className="field">原生配置目录<input className="text-input" value={path} required onChange={event=>setPath(event.target.value)}/></label>}
    <Field label="原生计费方式"><Select label="原生计费方式" value={billing} onChange={setBilling} items={[{value:"unknown",label:"由原生接口识别"},{value:"subscription",label:"原生订阅账号"},{value:"native_wallet",label:"原生账户余额"}]}/></Field>
    <small className="muted">{runtime==="codex_cli"?"通过 Codex 原生登录连接订阅账号。":"原生余额使用受任务配置控制。"}</small>
    <Button type="submit" variant="primary" disabled={busy||!name.trim()}>{connection?"保存连接":"创建连接"}</Button>
  </form>;
}

type ProfileInput={id:string; adapter:string; executable:string; model:string|null; reasoning_effort:string|null; enabled:boolean; display_name:string|null; connection_id:string; runtime_args:string[]|null};
function ProfileForm({profile,runtime,connections,busy,submit}:{profile?:Profile;runtime:RuntimeRow;connections:Connection[];busy:boolean;submit:(value:ProfileInput)=>void}) {
  const [connection,setConnection]=useState(profile?.connection_id||connections[0]?.id||"");
  const [error,setError]=useState("");
  function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields=new FormData(event.currentTarget);
    const value=(key:string)=>String(fields.get(key)||"").trim();
    try{
      const args:unknown= value("runtime_args") ? JSON.parse(value("runtime_args")) : null;
      if(args!==null&&(!Array.isArray(args)||!args.every(item=>typeof item==="string")))throw new Error("ACP 参数应为 JSON 字符串数组");
      if(!connection)throw new Error("请选择账号连接");
      submit({id:value("id"),adapter:runtime.id,executable:value("executable"),model:value("model")||null,reasoning_effort:value("reasoning_effort")||null,enabled:fields.has("enabled"),display_name:value("display_name")||null,connection_id:connection,runtime_args:args as string[]|null});
    }catch(failure){setError(describeError(failure));}
  }
  return <form className="option-stack" onSubmit={save}>
    <div className="option-grid"><label className="field">配置标识<input className="text-input" name="id" pattern="[a-z0-9][a-z0-9-]{0,62}" defaultValue={profile?.id} readOnly={!!profile} required/></label>
      <label className="field">显示名称<input className="text-input" name="display_name" maxLength={100} defaultValue={profile?.display_name}/></label></div>
    <Field label="账号连接"><Select label="账号连接" value={connection} onChange={setConnection} items={connections.map(item=>({value:item.id,label:item.name}))}/></Field>
    <label className="field">CLI 命令或路径<input className="text-input" name="executable" defaultValue={profile?.executable||runtime.executable||runtime.executables?.[0]} required/></label>
    {runtime.protocol==="acp"&&<label className="field">ACP 启动参数<input className="text-input" name="runtime_args" defaultValue={profile?.runtime_args?JSON.stringify(profile.runtime_args):""}/></label>}
    <div className="option-grid"><label className="field">默认模型<input className="text-input" name="model" defaultValue={profile?.model||""} placeholder="沿用原生"/></label>
      {runtime.id!=="deepseek_harness"&&<label className="field">默认推理强度<input className="text-input" name="reasoning_effort" defaultValue={profile?.reasoning_effort||""} placeholder="沿用原生"/></label>}</div>
    <label className="check-row"><input type="checkbox" name="enabled" defaultChecked={profile?.enabled??true}/>启用此配置</label>
    {error&&<p role="alert" className="inline-error">{error}</p>}
    <Button variant="primary" type="submit" disabled={busy}>保存配置</Button>
  </form>;
}
