import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { ArrowUp, Compass, Eye, FilePenLine, Play, Plus, Search, Sparkles, Zap } from "lucide-react";
import { Button, Select } from "../../components/ui/primitives";
import { api, describeError, taskPath } from "../../lib/api";
import type { NewTaskPreferences, Options, Priority, Profile, Project, Task, WorkMode } from "../../lib/types";
import { RunOptions, type Notify } from "../agent/RunOptions";
import { baseOptions, useStoredDraft } from "./drafts";
import { AttachmentStrip, useAttachments } from "./Attachments";

const DEFAULT_MAX_RUNS = 50;

const MODE_CARDS: {
  id: "quick_triage" | "investigate" | "balanced" | "exec_plan" | "systemic";
  label: string;
  hint: string;
  placeholder: string;
  readonly: boolean;
}[] = [
  {
    id: "quick_triage",
    label: "急查",
    hint: "着急排查版：结论先行、只抓 1–3 条核心证据即早停，原地只读不扫全仓。",
    placeholder: "例如：急查订单 xxx 扣款失败的直接原因，先给结论和最关键日志…",
    readonly: true,
  },
  {
    id: "investigate",
    label: "排查",
    hint: "常规排查版：拆假设、交叉核对日志/数据与源码，收敛完整根因与影响面。",
    placeholder: "例如：系统排查支付回调延迟的完整链路、影响面与修复方案…",
    readonly: true,
  },
  {
    id: "balanced",
    label: "原生",
    hint: "极简注入，100% 释放模型原生工程与协作能力，不附加框架仪式。",
    placeholder: "描述你要解决的问题或开发需求…",
    readonly: false,
  },
  {
    id: "exec_plan",
    label: "执行",
    hint: "大脑派活版：严格按既定方案与文件范围落地改码并跑测试，不发散讨论。",
    placeholder: "贴入已定好的修改方案和验收测试命令，直接交给高行动力模型落地…",
    readonly: false,
  },
  {
    id: "systemic",
    label: "系统",
    hint: "长程交付版：跨模块深度重构，保留目标记忆与多阶段交付验收。",
    placeholder: "描述跨模块整体目标与完成条件…",
    readonly: false,
  },
];

function modeIcon(id: (typeof MODE_CARDS)[number]["id"]) {
  if (id === "quick_triage") return <Zap size={14} />;
  if (id === "investigate") return <Search size={14} />;
  if (id === "exec_plan") return <Play size={13} />;
  if (id === "systemic") return <Compass size={14} />;
  return <Sparkles size={14} />;
}

function normalizeMode(priority?: Priority): (typeof MODE_CARDS)[number]["id"] {
  if (priority === "fastest_reliable" || priority === "quick_triage") return "quick_triage";
  if (priority === "investigate") return "investigate";
  if (priority === "exec_plan") return "exec_plan";
  if (priority === "systemic" || priority === "thorough") return "systemic";
  return "balanced";
}

function handleComposerKey(event: KeyboardEvent<HTMLTextAreaElement>, setText: (value: string) => void) {
  if (event.key !== "Enter" || event.nativeEvent.isComposing || event.keyCode === 229) return;
  if (event.metaKey || event.ctrlKey) {
    event.preventDefault();
    const input = event.currentTarget;
    const start = input.selectionStart;
    const end = input.selectionEnd;
    setText(input.value.slice(0, start) + "\n" + input.value.slice(end));
    requestAnimationFrame(() => {
      input.selectionStart = input.selectionEnd = start + 1;
    });
  } else if (!event.shiftKey && !event.altKey) {
    event.preventDefault();
    event.currentTarget.form?.requestSubmit();
  }
}

export function NewTask({
  profiles,
  projects,
  projectId,
  setProject,
  defaultOwner,
  disabled,
  addProject,
  onCreated,
  notify,
  remembered,
  remember,
}: {
  profiles: Profile[];
  projects: Project[];
  projectId: string;
  setProject: (id: string) => void;
  defaultOwner?: string;
  disabled: boolean;
  addProject: () => void;
  onCreated: (task: Task) => void;
  notify: Notify;
  remembered?: NewTaskPreferences;
  remember: (value: NewTaskPreferences) => void;
}) {
  const [goal, setGoal, clearGoal] = useStoredDraft("plypath.newGoal", "");
  const [patch, writePatch, clearPatch] = useStoredDraft<Options>("plypath.intent.new", {});
  const [workMode, setWorkMode] = useState<WorkMode>(() => remembered?.workspace_mode ?? "read_only");
  const options: Options = { ...baseOptions(undefined, defaultOwner), ...remembered?.execution_options, ...patch };
  const activeMode = normalizeMode(options.priority);
  const modeCard = MODE_CARDS.find((item) => item.id === activeMode) ?? MODE_CARDS[2];
  const [busy, setBusy] = useState(false);
  const attached = useAttachments("new");
  const [error, setError] = useState("");
  const selected = projects.find((p) => p.id === projectId);

  function persist(nextOptions = options, nextMode = workMode, nextProject = projectId) {
    remember({
      workspace_mode: nextMode,
      max_runs: DEFAULT_MAX_RUNS,
      allow_account_balance: true,
      require_integration: false,
      project_id: nextProject,
      execution_options: nextOptions,
    });
  }

  function pickMode(id: (typeof MODE_CARDS)[number]["id"]) {
    const target = MODE_CARDS.find((item) => item.id === id)!;
    const nextPatch: Options = { ...patch, priority: id };
    const nextOptions: Options = { ...options, priority: id };
    const nextWork: WorkMode = target.readonly ? "read_only" : "isolated_write";
    writePatch(nextPatch);
    setWorkMode(nextWork);
    persist(nextOptions, nextWork);
  }

  function toggleWorkMode() {
    const next: WorkMode = workMode === "read_only" ? "isolated_write" : "read_only";
    setWorkMode(next);
    persist(options, next);
  }

  useEffect(() => {
    if (projectId && remembered?.project_id !== projectId) persist();
  }, [projectId, remembered?.project_id]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || attached.busy || disabled || (!goal.trim() && !attached.files.length) || !selected) return;
    setBusy(true);
    setError("");
    try {
      const task = await api<Task>("/tasks", {
        project_id: selected.id,
        goal: goal.trim() || "请查看并分析这些附件。",
        owner_profile_id: options.owner_profile_id || "auto",
        workspace_mode: workMode,
        max_runs: DEFAULT_MAX_RUNS,
        allow_account_balance: true,
        require_integration: false,
        execution_options: { ...options, priority: activeMode, scope: "task" },
        request_id: crypto.randomUUID(),
        attachment_ids: attached.files.map((file) => file.id),
      });
      persist();
      attached.sent();
      clearGoal();
      clearPatch();
      onCreated(task);
    } catch (failure) {
      setError(describeError(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="new-task-view">
      <div className="new-task-heading">
        <h1>你想完成什么？</h1>
        <p>{modeCard.hint}</p>
      </div>
      <div className="mode-strip" role="radiogroup" aria-label="选择执行模式">
        {MODE_CARDS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="radio"
            aria-checked={activeMode === item.id}
            className={`mode-pill ${activeMode === item.id ? "mode-pill-active" : ""}`}
            onClick={() => pickMode(item.id)}
            disabled={busy || disabled}
          >
            {modeIcon(item.id)}
            <span>{item.label}</span>
          </button>
        ))}
      </div>
      <form onSubmit={(event) => void submit(event)} aria-label="新建任务" onDrop={attached.drop} onDragOver={attached.drag}>
        <div className="composer new-composer">
          <textarea
            aria-label="工程目标"
            autoFocus
            value={goal}
            onPaste={attached.paste}
            onChange={(event) => setGoal(event.target.value)}
            maxLength={30000}
            placeholder={modeCard.placeholder}
            onKeyDown={(event) => handleComposerKey(event, setGoal)}
          />
          <AttachmentStrip files={attached.files} remove={attached.remove} disabled={busy || attached.busy} />
          <div className="composer-bar">
            {attached.picker}
            <div className="new-project-controls">
              <Select
                label="任务项目"
                value={selected?.id || ""}
                placeholder="选择项目"
                onChange={(id) => {
                  setProject(id);
                  persist(options, workMode, id);
                }}
                disabled={!projects.length}
                items={projects.map((p) => ({ value: p.id, label: p.name }))}
              />
              {!projects.length && (
                <Button variant="ghost" onClick={addProject}>
                  <Plus size={15} />
                  添加项目
                </Button>
              )}
            </div>
            <RunOptions
              profiles={profiles}
              options={options}
              hidePriority
              onChange={(value) => {
                writePatch({ ...patch, ...value });
                persist({ ...options, ...value });
              }}
              notify={notify}
              disabled={busy || disabled}
            />
            <Button
              variant="chip"
              aria-label="切换只读或可写权限"
              onClick={toggleWorkMode}
              disabled={busy || disabled}
              title={workMode === "read_only" ? "当前只读（不改文件），点击切换为可写工作区" : "当前独立可写工作区，点击切换为只读"}
            >
              {workMode === "read_only" ? <Eye size={14} /> : <FilePenLine size={14} />}
              <span>{workMode === "read_only" ? "只读" : "可写"}</span>
            </Button>
            <Button
              variant="primary"
              type="submit"
              className="send-button"
              disabled={disabled || busy || attached.busy || (!goal.trim() && !attached.files.length) || !selected}
            >
              <ArrowUp size={16} />
              开始
            </Button>
          </div>
        </div>
        <div className="new-task-meta">
          <span className="muted">{selected ? `${selected.name} · ${workMode === "read_only" ? "只读零副作用" : "隔离 Git 工作区"}` : "请先选择一个项目"}</span>
          <span className="shortcut">
            <kbd>↵</kbd> 开始 · <kbd>⌘</kbd>
            <kbd>↵</kbd> 换行
          </span>
        </div>
        {error && (
          <p className="inline-error" role="alert">
            {error}
          </p>
        )}
        {attached.error && (
          <p className="inline-error" role="alert">
            {attached.error}
          </p>
        )}
      </form>
    </div>
  );
}

export function FollowupComposer({
  task,
  runCount,
  profiles,
  patch,
  changeOptions,
  clearOptions,
  disabled,
  replacesRun,
  notify,
  onSent,
  focusRef,
  canDeepDive,
}: {
  task: Task;
  runCount: number;
  profiles: Profile[];
  patch: Options;
  changeOptions: (options: Options) => void;
  clearOptions: () => void;
  disabled: boolean;
  replacesRun: boolean;
  notify: Notify;
  onSent: () => void;
  focusRef?: (focus: () => void) => void;
  canDeepDive?: boolean;
}) {
  const [text, setText, clear] = useStoredDraft(`plypath.draft.${task.id}`, "");
  const [busy, setBusy] = useState(false);
  const attached = useAttachments("task:" + task.id);
  const [error, setError] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const actualText = useRef(text);
  actualText.current = text;
  focusRef?.(() => {
    if (!actualText.current.trim()) setText("继续推进未完事项，并核对现有实现和验证依据。");
    input.current?.focus();
  });
  const defaults = baseOptions(task);
  const options = { ...defaults, ...patch };

  async function ensureCapacity() {
    if (runCount < task.max_runs && task.allow_account_balance) return;
    const nextMax = Math.min(100, Math.max(task.max_runs, runCount + 20));
    await api(
      taskPath(task.id) + "/policy",
      {
        max_runs: nextMax,
        allow_account_balance: true,
        require_integration: task.require_integration,
        expected_policy_revision: task.policy_revision || 0,
      },
      "PATCH",
    );
  }

  async function sendPayload(messageText: string, overridePatch?: Options) {
    if (disabled || busy || attached.busy || (!messageText.trim() && !attached.files.length)) return;
    setError("");
    setBusy(true);
    try {
      await ensureCapacity();
      await api(taskPath(task.id) + "/messages", {
        text: messageText.trim() || "请结合这些附件继续处理。",
        execution_options: overridePatch ?? patch,
        request_id: crypto.randomUUID(),
        attachment_ids: attached.files.map((file) => file.id),
      });
      if (actualText.current === text) clear();
      attached.sent();
      clearOptions();
      onSent();
    } catch (failure) {
      setError(describeError(failure));
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    await sendPayload(text);
  }

  return (
    <form className="followup-form" aria-label="继续沟通" onSubmit={(event) => void submit(event)} onDrop={attached.drop} onDragOver={attached.drag}>
      {canDeepDive && !replacesRun && (
        <div className="quick-followup-bar">
          <Button
            variant="chip"
            disabled={disabled || busy}
            onClick={() =>
              void sendPayload("基于上面的急查结论，请按常规排查模式进一步深挖完整链路、影响范围与修复建议。", {
                ...patch,
                priority: "investigate",
                scope: "task",
              })
            }
          >
            <Search size={13} />
            <span>顺着结论继续深挖（切常规排查）</span>
          </Button>
        </div>
      )}
      <div className="composer followup-composer">
        <textarea
          aria-label="补充要求"
          ref={input}
          maxLength={30000}
          value={text}
          onPaste={attached.paste}
          onChange={(event) => setText(event.target.value)}
          placeholder="继续追问，或切换大脑/模式深入处理…"
          onKeyDown={(event) => handleComposerKey(event, setText)}
        />
        <AttachmentStrip files={attached.files} remove={attached.remove} disabled={busy || attached.busy} />
        <div className="composer-bar">
          {attached.picker}
          <RunOptions
            profiles={profiles}
            options={options}
            taskDefault={defaults.owner_profile_id}
            onChange={(value) => changeOptions({ ...patch, ...value })}
            notify={notify}
            disabled={disabled || busy}
          />
          <Button
            variant="primary"
            type="submit"
            className="send-button"
            disabled={disabled || busy || attached.busy || (!text.trim() && !attached.files.length)}
          >
            <ArrowUp size={16} />
            发送
          </Button>
        </div>
      </div>
      {replacesRun && options.owner_profile_id !== task.current_owner && (
        <p className="muted composer-handoff">发送后将停止当前运行，并由新选定的大脑无缝接续。</p>
      )}
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
      {attached.error && (
        <p className="inline-error" role="alert">
          {attached.error}
        </p>
      )}
    </form>
  );
}
