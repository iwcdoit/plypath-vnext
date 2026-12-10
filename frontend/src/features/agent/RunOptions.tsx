import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ChevronDown, CodeXml, Gauge, Network, Plus, RefreshCw, Sparkles, Zap } from "lucide-react";
import { RadioGroup, Tabs } from "radix-ui";
import { Button, Dialog, Field, Popover, Select } from "../../components/ui/primitives";
import { api, describeError } from "../../lib/api";
import { modelName, priorities, profileName } from "../../lib/display";
import type { Assignment, Catalog, Options, Preset, Priority, Profile, Speed } from "../../lib/types";

export const nativeChoice = "__native__";
export type Notify = (text: string) => void;

type Panel = "agent" | "model" | "priority";
type Props = {
  profiles: Profile[]; options: Options; onChange: (patch: Options) => void;
  notify: Notify; disabled?: boolean; taskDefault?: string; ownerPinned?: boolean; hidePriority?: boolean;
};

export function ownerChoices(profiles: Profile[]) {
  return profiles.filter(profile => profile.enabled && profile.connection_enabled !== false).map(profile => {
    const name = profileName(profile);
    const connection = profile.connection_name;
    return {value:profile.id, label:connection && connection !== name && connection !== "本机原生账号" ? `${name} · ${connection}` : name};
  });
}

export function ownerChange(): Options {
  return {model:null,reasoning_effort:null,owner_speed:"native"};
}

const priorityHelp: Record<"quick_triage" | "investigate" | "balanced" | "exec_plan" | "systemic", string> = {
  quick_triage: "着急排查版：结论先行、只抓 1–3 条决定性证据即早停，不做面面俱到的全量扫描。",
  investigate: "常规排查版：拆假设、交叉核对日志/数据与源码，收敛完整根因、影响面与修复建议。",
  balanced: "原生均衡：极简提示词，100% 释放模型原生工程与协作能力，不附加冗余框架流程。",
  exec_plan: "大脑派活版：严格按既定方案与文件范围落地改码并跑测试，不发散讨论架构。",
  systemic: "系统长跑：关注整体目标、模块关系、目标记忆与集成交付。",
};

const parallelChoices = Array.from({length:7}, (_, index) => {
  const value = String(index + 1);
  return {value, label:value};
});

const catalogRequests = new Map<string, Promise<Catalog>>();
function readCatalog(profile: Profile, refresh: boolean) {
  const key = [profile.id, profile.connection_generation, profile.adapter, profile.executable].join(":");
  if (!refresh && profile.model_catalog?.models.length) return Promise.resolve(profile.model_catalog);
  let request = catalogRequests.get(key);
  if (refresh || !request) {
    request = api<Catalog>("/agents/" + encodeURIComponent(profile.id) + "/models", {});
    catalogRequests.set(key, request);
    void request.catch(() => { if (catalogRequests.get(key) === request) catalogRequests.delete(key); });
  }
  return request;
}

function ModelFields({profile, model, effort, speed, change, owner}: {
  profile: Profile; model?:string|null; effort?:string|null; speed?:Speed; change:(patch: Options)=>void; owner:boolean;
}) {
  const [catalog, setCatalog] = useState<Catalog | undefined>(profile.model_catalog);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [custom, setCustom] = useState(model || "");
  const [manual, setManual] = useState(false);
  const [refreshCount, refresh] = useState(0);
  useEffect(() => {
    let active = true;
    setLoading(true);
    readCatalog(profile, refreshCount > 0).then(result => {
      if (active) { setCatalog(result); setError(""); }
    }).catch(failure => {
      if (active) setError(describeError(failure));
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [profile.id, profile.connection_generation, profile.executable, refreshCount]);

  const selected = model || nativeChoice;
  const models = catalog?.models || [];
  const inherited = profile.model || profile.capability?.native_model?.model;
  const shownModel = model || inherited;
  const info = models.find(item => item.id === shownModel);
  const selectedEffort = effort || nativeChoice;
  const efforts = info?.reasoning_efforts?.slice() || [];
  if (effort && !efforts.includes(effort)) efforts.push(effort);
  if (profile.reasoning_effort && !efforts.includes(profile.reasoning_effort)) efforts.push(profile.reasoning_effort);
  const usesSpeed = owner && ["codex_cli","claude_code_cli"].includes(profile.adapter);
  const fast = profile.adapter === "codex_cli" ? info?.fast !== false : info?.fast === true;
  const choices = [
    {value:nativeChoice, label:inherited ? `沿用原生 · ${modelName(inherited, profile)}` : "沿用原生"},
    ...models.map(option => ({value:option.id,label:option.name})),
  ];
  if (model && !models.some(option => option.id === model)) choices.push({value:model,label:modelName(model,profile)});
  function choose(value: string) {
    const next = models.find(item => item.id === value);
    const patch: Options = {model: value === nativeChoice ? null : value};
    const previousEffort = effort || profile.reasoning_effort;
    if (owner && previousEffort && next && !next.reasoning_efforts?.includes(previousEffort) && !next.reasoning_unknown) {
      patch.reasoning_effort = next.default_reasoning_effort || next.reasoning_efforts?.[0] || null;
    }
    if (owner && speed === "fast" && (next?.fast === false || profile.adapter === "claude_code_cli" && next?.fast !== true)) {
      patch.owner_speed = "native";
    }
    change(patch);
  }
  return <div className="option-stack">
    <Field label={owner ? "负责人模型" : "协作者模型"}>
      <Select label={owner ? "负责人模型" : "协作者模型"} value={selected} items={choices} onChange={choose}/>
    </Field>
    <div className="inline-actions model-tools">
      <Button variant="ghost" disabled={loading} onClick={() => refresh(refreshCount + 1)}>
        <RefreshCw size={13} className={loading ? "spinner" : undefined}/>{loading ? "正在读取" : "刷新原生目录"}
      </Button>
      <Button variant="ghost" onClick={() => setManual(!manual)} aria-expanded={manual}>输入模型 ID</Button>
    </div>
    {manual && <div className="inline-actions model-manual">
      <input className="text-input" aria-label="模型 ID" value={custom} onChange={event => setCustom(event.target.value)} maxLength={200} placeholder="原生账号可用的模型 ID"/>
      <Button onClick={() => { choose(custom.trim()); setManual(false); }} disabled={!custom.trim()}>选用</Button>
    </div>}
    {error && <small className="error-text" role="alert">{error}</small>}
    {!loading && catalog?.reason && !models.length && <small className="muted">{catalog.reason}</small>}
    {owner && profile.adapter !== "deepseek_harness" && (efforts.length > 0 || usesSpeed) && <div className="option-grid">
      {efforts.length > 0 && <Field label="推理强度">
        <Select label="推理强度" value={selectedEffort} onChange={value => change({reasoning_effort:value === nativeChoice ? null : value})}
          items={[{value:nativeChoice,label:"沿用原生"}, ...efforts.map(value => ({value,label:value}))]}/>
      </Field>}
      {usesSpeed && <Field label="原生加速">
        <Select label="原生加速" value={speed || "native"} onChange={value => change({owner_speed:value as Speed})}
          items={[{value:"native",label:"沿用原生"},{value:"standard",label:"普通"},{value:"fast",label:"Fast",disabled:!fast}]}/>
      </Field>}
    </div>}
    {profile.adapter === "deepseek_harness" && <small className="muted">沿用 DeepSeek 原生账号和推理强度。模型 ID 由原生账号解析。</small>}
  </div>;
}

function CombinationSection({title, detail, children}: {title:string;detail?:string;children:ReactNode}) {
  return <details className="compact-disclosure combination-section">
    <summary>
      <span className="combination-summary"><strong>{title}</strong>{detail && <small>{detail}</small>}</span>
      <ChevronDown size={14} aria-hidden="true"/>
    </summary>
    <div className="option-stack">{children}</div>
  </details>;
}

function CollaboratorSettings({profiles, candidates, options, onChange}: Pick<Props,"profiles"|"options"|"onChange"> & {candidates:Profile[]}) {
  const solo = options.collaboration_preference === "never";
  const restricted = options.collaborator_selection === "restricted";
  const chosen = options.collaborator_profiles ?? [];
  const assignments = options.assignments ?? [];
  const required = new Set(assignments.filter(item => item.requirement === "required").map(item => item.profile_id));
  const preferred = options.preferred_collaborator || nativeChoice;
  const profileChoices = profiles.map(profile => ({value:profile.id,label:profileName(profile)}));
  const choices = candidates.map(profile => ({value:profile.id,label:profileName(profile)}));
  const preferredOutsideRange = preferred !== nativeChoice && !choices.some(item => item.value === preferred);
  const nextCandidate = candidates.find(profile => profile.id !== options.owner_profile_id) || candidates[0];
  const legacyPriority = !restricted && (options.collaborator_selection === "preferred" || chosen.length > 0);
  const checklist = [...profileChoices,
    ...chosen.filter(id => !profileChoices.some(item => item.value === id)).map(id => ({value:id,label:`${profileName(undefined,id)}（不可用）`}))];
  const detail = solo ? "独立执行 · 保留协作者设置" :
    `${restricted ? `已选 ${chosen.length} 位` : "所有可用"} · 并行上限 ${options.max_parallel_delegations ?? 2}`;

  function changeScope(value: string) {
    if (value === "auto") {
      onChange({collaborator_selection:"auto",collaborator_profiles:[]});
      return;
    }
    // Start the shortlist with the user's existing selections and explicit preferences.
    const selected = [...new Set([...required, preferred, ...chosen])]
      .filter(id => profiles.some(profile => profile.id === id)).slice(0,20);
    onChange({collaborator_selection:"restricted",collaborator_profiles:selected,
      ...(preferred !== nativeChoice && !selected.includes(preferred) && {preferred_collaborator:null})});
  }

  function toggleCandidate(id: string, checked: boolean) {
    const next = checked ? [...chosen,id] : chosen.filter(value => value !== id);
    onChange({collaborator_profiles:next,
      ...(restricted && !checked && preferred === id && {preferred_collaborator:null})});
  }

  function changeAssignment(index:number, patch:Partial<Assignment>) {
    onChange({assignments:assignments.map((item,i) => i === index ? {...item,...patch} : item)});
  }

  function unavailableChoice(id: string) {
    const name = profileName(profiles.find(profile => profile.id === id),id);
    return {value:id,label:`${name}（不可选）`,disabled:true};
  }

  return <CombinationSection title="协作者与分工" detail={detail}>
    <Field label="协作者范围">
      <Select label="协作者范围" value={restricted ? "restricted" : "auto"} onChange={changeScope}
        items={[{value:"auto",label:"所有可用协作者"},{value:"restricted",label:"仅限所选协作者"}]}/>
    </Field>
    {(restricted || legacyPriority) && <div className="combination-candidates">
      <div className="field-label">{restricted ? "可委托的协作者" : "已保存的优先名单"}</div>
      <div className="check-list" role="group" aria-label={restricted ? "可委托的协作者" : "已保存的优先名单"}>
        {checklist.map(({value,label}) => {
          const checked = chosen.includes(value);
          const locked = restricted && required.has(value) && checked;
          return <label key={value}>
            <input type="checkbox" checked={checked} disabled={locked || !checked && chosen.length >= 20}
              onChange={event => toggleCandidate(value,event.target.checked)}/>
            <span>{label}{locked && <small> · 必须分工</small>}</span>
          </label>;
        })}
      </div>
      {restricted && !chosen.length && <p className="warning-text">请至少选择一位协作者。</p>}
      {legacyPriority && <p className="muted">此名单用于优先选择，其他可用 Agent 也可受委托。</p>}
    </div>}
    <div className="option-grid combination-limits">
      <Field label="并行上限">
        <Select label="并行上限" value={String(options.max_parallel_delegations ?? 2)} items={parallelChoices}
          onChange={value => onChange({max_parallel_delegations:Number(value)})}/>
      </Field>
      <Field label="首选协作者">
        <Select label="首选协作者" value={preferred} onChange={value => onChange({preferred_collaborator:value === nativeChoice ? null : value})}
          items={[{value:nativeChoice,label:"由负责人选择"},...choices,
            ...(preferredOutsideRange ? [unavailableChoice(preferred)] : [])]}/>
      </Field>
    </div>
    {preferredOutsideRange && <p className="warning-text">首选协作者当前不可用，请重新选择。</p>}
    <Field label="负责人职责（可选）">
      <textarea aria-label="负责人职责" className="text-input" rows={2} maxLength={2000} value={options.owner_responsibility || ""}
        placeholder="由负责人根据任务自主决定" onChange={event => onChange({owner_responsibility:event.target.value})}/>
    </Field>
    <CombinationSection title="指定分工" detail={assignments.length ? `已设置 ${assignments.length} 项` : "可指定执行者与工作内容"}>
      {assignments.map((assignment,index) => {
        const outsideRange = !candidates.some(profile => profile.id === assignment.profile_id);
        return <section className="assignment" key={index}>
          <div className="option-grid">
            <Select label={`分工 ${index+1} 执行者`} value={assignment.profile_id} onChange={value => changeAssignment(index,{profile_id:value})}
              items={[...choices,...(outsideRange ? [unavailableChoice(assignment.profile_id)] : [])]}/>
            <Select label={`分工 ${index+1} 约束`} value={assignment.requirement}
              items={[{value:"preferred",label:"优先"},{value:"required",label:"必须",disabled:solo || outsideRange}]}
              onChange={value => changeAssignment(index,{requirement:value as Assignment["requirement"]})}/>
          </div>
          {outsideRange && <small className="warning-text">执行者当前不可选，请调整协作者范围或执行者。</small>}
          <textarea className="text-input" aria-label={`分工 ${index+1} 内容`} rows={2} maxLength={2000}
            placeholder="描述这位协作者负责的工作" value={assignment.responsibility}
            onChange={event => changeAssignment(index,{responsibility:event.target.value})}/>
          <Button variant="ghost" onClick={() => onChange({assignments:assignments.filter((_,i) => i !== index)})}>移除此项</Button>
        </section>;
      })}
      <Button disabled={!nextCandidate || assignments.length >= 20} onClick={() => {
        if (nextCandidate) onChange({assignments:[...assignments,{profile_id:nextCandidate.id,requirement:"preferred",responsibility:""}]});
      }}><Plus size={14}/>添加分工</Button>
    </CombinationSection>
  </CombinationSection>;
}

export function RunOptions(props: Props) {
  const { profiles, options, onChange, notify, disabled, taskDefault, ownerPinned, hidePriority } = props;
  const collaborationHelpId = useId();
  const [panel, setPanel] = useState<Panel | null>(null);
  const [role, chooseRole] = useState("owner");
  const [workerId, setWorker] = useState("");
  const [presets, setPresets] = useState<Preset[]>([]);
  const [presetName, namePreset] = useState("");
  const [saving, savePreset] = useState(false);
  const [busy, setBusy] = useState(false);
  const openPanel = useRef<{panel:Panel|null; saving:boolean}>({panel,saving});
  openPanel.current = {panel,saving};
  const available = profiles.filter(profile => profile.enabled && profile.connection_enabled !== false);
  const owner = available.find(profile => profile.id === options.owner_profile_id);
  const workerCandidates = available.filter(p => options.collaborator_selection !== "restricted" || options.collaborator_profiles?.includes(p.id));
  const workers = workerCandidates.filter(p => p.id !== owner?.id || options.collaborator_profiles?.includes(p.id) || p.id === options.preferred_collaborator || options.assignments?.some(item => item.profile_id === p.id));
  const worker = workers.find(profile => profile.id === workerId) || workers.find(profile => profile.id === options.preferred_collaborator) || workers[0];
  const ownerModel = options.model || owner?.model || owner?.capability?.native_model?.model;
  const priority: "quick_triage" | "investigate" | "balanced" | "exec_plan" | "systemic" =
    options.priority === "thorough" ? "systemic"
    : options.priority === "fastest_reliable" ? "quick_triage"
    : (options.priority || "balanced");
  const collaboration = options.collaboration_preference ?? "on_demand";
  const hasRequiredAssignment = options.assignments?.some(assignment => assignment.requirement === "required");
  const expand = (value: Panel) => (open: boolean) => setPanel(current => open ? value : current === value ? null : current);
  const restoreFocus = (from: Panel) => (event: Event) => {
    const target = openPanel.current;
    if (target.saving || (target.panel && target.panel !== from)) event.preventDefault();
  };
  const modelDetail = ownerModel ? modelName(ownerModel, owner) : options.owner_speed === "fast" ? "Fast" : undefined;
  function selectOwner(id: string) {
    if (id === options.owner_profile_id) return;
    chooseRole("owner");
    onChange({owner_profile_id:id,...ownerChange(),...(taskDefault ? {scope:"task"} : {})});
  }
  useEffect(() => {
    if (panel !== "agent") return;
    let active = true;
    api<Preset[]>("/presets").then(value => {if(active) setPresets(value);}).catch(error => {if(active) notify(describeError(error));});
    return () => {active=false;};
  }, [panel]);
  async function persistPreset() {
    if (!presetName.trim()) return;
    setBusy(true);
    try {
      const id = "preset-" + crypto.randomUUID().slice(0,8);
      const {scope: _scope, ...settings} = options;
      const execution_options: Options = {
        collaborator_selection:"auto",collaborator_profiles:[],collaborator_models:{},
        owner_responsibility:"",assignments:[],model:null,reasoning_effort:null,...settings,
      };
      await api("/presets/" + id,{id,name:presetName.trim(),execution_options,expected_revision:0},"PUT");
      savePreset(false);
      notify("偏好组合已保存");
    } catch (error) { notify(describeError(error)); }
    finally { setBusy(false); }
  }
  function applyPreset(preset: Preset) {
    const saved = preset.execution_options;
    const changesOwner = saved.owner_profile_id && saved.owner_profile_id !== options.owner_profile_id;
    if (changesOwner) chooseRole("owner");
    onChange(changesOwner ? {...ownerChange(),...saved,...(taskDefault ? {scope:"task"} : {})} : saved);
    setPanel(null);
    notify(`已应用 ${preset.name}`);
  }

  return <div className="run-options" aria-label="运行设置">
    <Popover label="Agent 组合" open={panel === "agent"} setOpen={expand("agent")} onCloseAutoFocus={restoreFocus("agent")} className="combination-popover"
      trigger={<Button variant="chip" aria-label="Agent 组合" disabled={disabled}><Network size={15}/><span>{owner ? profileName(owner) : "Agent 组合"}</span><ChevronDown size={12}/></Button>}>
      <div className="option-stack">
        {!ownerPinned&&<Field label="负责人">
          <Select label="负责人" value={options.owner_profile_id || "auto"} onChange={selectOwner}
            items={[{value:"auto",label:"自主选择"},...ownerChoices(available)]}/>
        </Field>}
        {taskDefault&&<Field label="生效范围">
          <Select label="生效范围" value={options.scope || "this_turn"} onChange={value => onChange({scope:value as Options["scope"]})}
            items={[{value:"task",label:"持续此任务"},{value:"this_turn",label:"仅本轮"}]}/>
          <small className="muted">{options.scope==="task"?"发送后，此配置将成为任务默认。":
            `本轮结束后恢复任务默认 · ${profileName(available.find(profile=>profile.id===taskDefault),taskDefault)}`}</small>
        </Field>}
        <Field label="协作方式">
          <RadioGroup.Root aria-label="协作方式" aria-describedby={collaborationHelpId} className="segmented combination-mode"
            value={collaboration} onValueChange={value => onChange({collaboration_preference:value as Options["collaboration_preference"]})}>
            <RadioGroup.Item value="on_demand">按需协作</RadioGroup.Item>
            <RadioGroup.Item value="never" disabled={hasRequiredAssignment && collaboration !== "never"}>独立执行</RadioGroup.Item>
          </RadioGroup.Root>
          <small className={hasRequiredAssignment ? "warning-text" : "muted"} id={collaborationHelpId}>
            {hasRequiredAssignment ? "将「必须」分工调整为「优先」或移除后，可独立执行。" :
              collaboration === "never" ? "本轮由负责人独立处理。" : "负责人自主决定是否委托、如何分工。"}
          </small>
        </Field>
        <CollaboratorSettings profiles={available} candidates={workerCandidates} options={options} onChange={onChange}/>
        <CombinationSection title="偏好组合" detail={presets.length ? `已保存 ${presets.length} 组` : undefined}>
          {presets.map(preset => <Button variant="ghost" className="combination-preset" key={preset.id}
            disabled={ownerPinned && !!preset.execution_options.owner_profile_id && preset.execution_options.owner_profile_id !== options.owner_profile_id}
            onClick={() => applyPreset(preset)}>{preset.name}</Button>)}
          <Button onClick={() => {setPanel(null);namePreset("");savePreset(true);}}>保存当前组合</Button>
        </CombinationSection>
      </div>
    </Popover>
    <Popover label="模型配置" open={panel === "model"} setOpen={expand("model")} onCloseAutoFocus={restoreFocus("model")} className="model-popover"
      trigger={<Button variant="chip" aria-label="模型配置" disabled={disabled}><CodeXml size={15}/><span>{modelDetail || "模型配置"}</span>{options.owner_speed === "fast" && <Zap className="fast-glyph" size={13}/>}<ChevronDown size={12}/></Button>}>
      <Tabs.Root value={role} onValueChange={chooseRole}>
        <Tabs.List aria-label="模型角色" className="segmented"><Tabs.Trigger value="owner">负责人</Tabs.Trigger><Tabs.Trigger value="worker">协作者{Object.keys(options.collaborator_models || {}).length > 0 ? ` · ${Object.keys(options.collaborator_models || {}).length}` : ""}</Tabs.Trigger></Tabs.List>
        <Tabs.Content value="owner" className="role-content">
          {owner ? <><div className="option-context">{profileName(owner)}</div><ModelFields key={owner.id} profile={owner} owner model={options.model} effort={options.reasoning_effort} speed={options.owner_speed} change={onChange}/></>
            : <div className="option-stack"><p className="muted">选择负责人后可设置该 Runtime 的模型。</p><Button onClick={() => setPanel("agent")}>选择负责人</Button></div>}
        </Tabs.Content>
        <Tabs.Content value="worker" className="role-content">
          {options.collaboration_preference === "never" ? <p className="muted">独立执行已开启。可在「Agent 组合」启用协作。</p> : worker ? <>
            <Field label="要配置的协作者"><Select label="要配置的协作者" value={worker.id} onChange={setWorker} items={workers.map(p => ({
              value:p.id, label:profileName(p) + (options.collaborator_models?.[p.id] ? ` · ${modelName(options.collaborator_models[p.id],p)}` : ""),
            }))}/></Field>
            <ModelFields key={worker.id} profile={worker} model={options.collaborator_models?.[worker.id]} owner={false} change={patch => {
              const next = {...options.collaborator_models};
              if (patch.model) next[worker.id] = patch.model;
              else delete next[worker.id];
              onChange({collaborator_models:next});
            }}/>
            <small className="muted">负责人实际委托此协作者时，采用这里的模型。</small>
          </> : <p className="muted">请先在 Agent 组合选择协作者。</p>}
        </Tabs.Content>
      </Tabs.Root>
    </Popover>
    {!hidePriority && <Popover label="执行目标" open={panel === "priority"} setOpen={expand("priority")} onCloseAutoFocus={restoreFocus("priority")}
      trigger={<Button variant="chip" aria-label="执行目标" disabled={disabled}><Gauge size={16}/><span>{priorities[priority]}</span><ChevronDown size={12}/></Button>}>
      <RadioGroup.Root value={priority} onValueChange={value => onChange({priority:value as Priority})} aria-label="执行目标选项" className="segmented priority-segments">
        {(["quick_triage","investigate","balanced","exec_plan","systemic"] as const).map(value =>
          <RadioGroup.Item className="segmented-item" key={value} value={value}>{value === "systemic" && <Sparkles size={13}/>} {priorities[value]}</RadioGroup.Item>)}
      </RadioGroup.Root>
      <p className="priority-help">{priorityHelp[priority]}</p>
      {!taskDefault&&<details className="compact-disclosure"><summary><span>生效范围</span><ChevronDown size={14}/></summary>
        <div className="option-stack"><Select label="生效范围" value={options.scope || "this_turn"} onChange={value => onChange({scope:value as Options["scope"]})}
          items={[{value:"this_turn",label:"仅下次运行"},{value:"task",label:"持续此任务"}]}/>
          <small className="muted">仅下次运行后，将恢复任务默认配置。</small></div>
      </details>}
    </Popover>}
    {saving && <Dialog title="保存偏好组合" onClose={() => savePreset(false)} description="在其他任务中快速应用 Agent、模型和执行目标。"
      footer={<Button variant="primary" disabled={!presetName.trim() || busy} onClick={() => void persistPreset()}>保存组合</Button>}>
      <label className="field">组合名称<input className="text-input" value={presetName} maxLength={100} onChange={event => namePreset(event.target.value)}/></label>
    </Dialog>}
  </div>;
}
