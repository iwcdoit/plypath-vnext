import { useCallback, useRef, useState } from "react";
import { Activity, Check, ChevronDown, CircleHelp, FolderGit2, GitBranch, Layers, MessageSquare, Play, Square } from "lucide-react";
import { Tabs } from "radix-ui";
import { Button, Dialog, Status } from "../../components/ui/primitives";
import { api, describeError, taskPath } from "../../lib/api";
import { activeStates, errorLabels, hasPending, modelName, pendingActions, priorities, runName, selectedModel, taskStatus, taskTitle } from "../../lib/display";
import type { Action, Delivery, Options, Profile, Run, Task } from "../../lib/types";
import type { Notify } from "../agent/RunOptions";
import { Conversation } from "../conversation/Conversation";
import { ArtifactDialog, Deliveries, RunDialog } from "../delivery/Delivery";
import { ActivityLog, Collaboration, HumanActions, RunProgress } from "../execution/Execution";
import { ResumeDialog } from "../settings/Dialogs";
import { FollowupComposer } from "./Composer";
import { GoalRecord, NotesDialog } from "./GoalRecord";
import { baseOptions, useStoredDraft } from "./drafts";
import { useTask } from "./use-task";
import { WorkspaceDetails } from "./WorkspaceDetails";

type Modal = { kind: "artifact"; title: string; refPath: string } | { kind: "run"; run: Run }
  | { kind: "resume" | "notes" | "goal" | "workspaces" };

export function TaskPage({
  taskId,
  profiles,
  notify,
  onTask,
  disabled,
}: {
  taskId: string;
  profiles: Profile[];
  notify: Notify;
  onTask: (task: Task) => void;
  disabled: boolean;
}) {
  const { detail, events, error, disconnected, refresh } = useTask(taskId, onTask);
  const [tab, setTab] = useState("conversation");
  const [deliveryId, setDeliveryId] = useState<string>();
  const [modal, setModal] = useState<Modal | null>(null);
  const [busy, setBusy] = useState(false);
  const [patch, setPatch, clearPatch] = useStoredDraft<Options>("plypath.intent." + taskId, {});
  const scroll = useRef<HTMLDivElement>(null);
  const focusDraft = useRef<() => void>(() => {});
  const openRun = useCallback((run: Run) => setModal({ kind: "run", run }), []);
  const openArtifact = useCallback((title: string, refPath: string) => setModal({ kind: "artifact", title, refPath }), []);
  const openDelivery = useCallback((id?: string) => {
    setDeliveryId(id);
    setTab("deliverables");
    if (scroll.current) scroll.current.scrollTop = 0;
  }, []);
  function switchTab(value: string) {
    setTab(value);
    if (scroll.current) scroll.current.scrollTop = 0;
  }
  function manipulate(action: () => Promise<unknown>, success?: string) {
    if (busy || disabled) return;
    setBusy(true);
    void (async () => {
      try {
        await action();
        await refresh();
        if (success) notify(success);
      } catch (failure) {
        notify(describeError(failure));
      } finally {
        setBusy(false);
      }
    })();
  }
  if (!detail) {
    return (
      <div className="loading-view" role="status">
        {error ? (
          <>
            <CircleHelp size={22} />
            <p>{error}</p>
            <Button onClick={() => void refresh()}>重新连接</Button>
          </>
        ) : (
          <p>正在载入任务…</p>
        )}
      </div>
    );
  }
  const { task, runs } = detail;
  const path = taskPath(task.id);
  const active = runs.some((run) => activeStates.has(run.state));
  const currentOwner = runs.filter((run) => run.epoch === task.epoch && run.purpose === "owner").at(-1);
  const activeOwner = runs.filter((run) => run.purpose === "owner" && (run.state === "running" || run.state === "starting")).at(-1);
  const shownOwner = activeOwner || currentOwner;
  const recovery =
    currentOwner?.state === "quota_blocked"
      ? "quota"
      : currentOwner?.error && ["account_changed", "account_unverified", "native_auth_required", "connection_disabled"].includes(currentOwner.error)
        ? "identity"
        : undefined;
  const ownerActive = runs.some((run) => run.purpose === "owner" && activeStates.has(run.state));
  const closed = ["completed", "cancelled"].includes(task.status);
  const actions = detail.human_actions.filter((action) => pendingActions.has(action.state));
  const unfinished = hasPending(detail.goal_state);
  const arranging = task.continuation?.state === "evaluating";
  const currentDelivery = detail.deliverables.find((item) => item.id === task.current_deliverable_id);
  const hasCodeChanges = Boolean(currentDelivery?.changed_files?.length);
  const isReadOnly = task.workspace_mode === "read_only";
  const currentPriority = shownOwner?.execution_options?.priority || task.current_execution_options?.priority;
  const canDeepDive =
    isReadOnly &&
    !active &&
    !closed &&
    task.status === "delivered" &&
    (currentPriority === "quick_triage" || currentPriority === "fastest_reliable");
  const status = task.status === "cancelled" && active ? "cancelling" : ownerActive ? (currentOwner?.state ?? "running") : taskStatus(task);
  const policyBlocked = disabled || disconnected;
  const close = () => setModal(null);

  function answer(action: Action, selection: string) {
    const actionPath = "/actions/" + encodeURIComponent(action.id);
    if (action.kind === "runtime_permission") manipulate(() => api(actionPath + "/permission", { option_id: selection }));
    else if (selection === "retry") manipulate(() => api(actionPath + "/retry", { expected_commit: action.commit }));
    else
      manipulate(() =>
        api(actionPath + "/respond", {
          approve: selection === "approve",
          expected_commit: action.commit,
          expected_preparation: action.preparation_id,
        }),
      );
  }
  function integrate(delivery: Delivery) {
    manipulate(async () => {
      await api("/deliverables/" + delivery.id + "/integration-action", {});
      switchTab("conversation");
    });
  }

  return (
    <section className="task-page" aria-labelledby="task-title">
      <Tabs.Root className="workbench-tabs" value={tab} onValueChange={switchTab}>
        <header className="task-header">
          <div className="pane-width">
            <div className="task-heading">
              <div className="task-heading-copy">
                <h1 id="task-title">
                  <button type="button" onClick={() => setModal({ kind: "goal" })} title="查看完整任务目标">
                    {taskTitle(task.goal)}
                  </button>
                </h1>
                <div className="task-meta">
                  <Status value={status} />
                  {shownOwner && (
                    <button type="button" className="meta-pill-btn" onClick={() => openRun(shownOwner)} title="查看本次运行详情">
                      {runName(shownOwner)}
                      {selectedModel(shownOwner) ? ` · ${modelName(selectedModel(shownOwner), shownOwner.profile_snapshot)}` : ""}
                    </button>
                  )}
                  {currentPriority && <span className="meta-badge">{priorities[currentPriority]}</span>}
                  <span>{isReadOnly ? "只读" : "可写工作区"}</span>
                  {!isReadOnly && (
                    <>
                      {task.repositories?.length ? (
                        <details className="repository-scope">
                          <summary>
                            {task.repositories.length} 个仓库 <ChevronDown size={12} />
                          </summary>
                          <div className="repository-popup">
                            {task.repositories.map((repo) => (
                              <div key={repo.path}>
                                <strong>{repo.name}</strong>
                                <code>{repo.target_branch || repo.branch}</code>
                              </div>
                            ))}
                          </div>
                        </details>
                      ) : (
                        task.target_branch && (
                          <span>
                            <GitBranch size={13} />
                            {task.target_branch}
                          </span>
                        )
                      )}
                      <Button variant="ghost" aria-label="工作区详情" onClick={() => setModal({ kind: "workspaces" })}>
                        <FolderGit2 size={14} />
                        工作区
                      </Button>
                    </>
                  )}
                </div>
              </div>
              <div className="task-controls">
                {active && !closed && (
                  <Button variant="danger" disabled={policyBlocked || busy} onClick={() => manipulate(() => api(path + "/cancel", {}))}>
                    <Square size={13} />
                    停止
                  </Button>
                )}
                {!ownerActive && !closed && (recovery || task.status === "interrupted" || currentOwner?.state === "failed") && (
                  <Button disabled={policyBlocked || busy} onClick={() => setModal({ kind: "resume" })}>
                    <Play size={13} />
                    {recovery ? "换账号继续" : "继续"}
                  </Button>
                )}
              </div>
            </div>
            <RunProgress detail={detail} events={events} disconnected={disconnected} />
            {recovery && (
              <p className="warning-text" role="status">
                {recovery === "quota"
                  ? "当前通道额度或速率受限，已有进度已保存，可切换其他模型继续。"
                  : currentOwner?.message || errorLabels[currentOwner?.error || ""] || "当前账号连接异常，可切换其他模型继续。"}
              </p>
            )}
            {!ownerActive && task.continuation?.reason && (
              <p className="warning-text" role="status">
                {task.continuation.reason}
              </p>
            )}
            <Tabs.List className="task-tab-list" aria-label="任务详情">
              <Tabs.Trigger value="conversation">
                <MessageSquare size={15} />
                对话
              </Tabs.Trigger>
              {(!isReadOnly || detail.deliverables.some((d) => d.changed_files.length > 0)) && (
                <Tabs.Trigger value="deliverables">
                  <Layers size={15} />
                  交付物{detail.deliverables.length > 0 && <span className="count">{detail.deliverables.length}</span>}
                </Tabs.Trigger>
              )}
              <Tabs.Trigger value="activity">
                <Activity size={15} />
                运行记录
              </Tabs.Trigger>
            </Tabs.List>
          </div>
        </header>
        <div className="task-scroll" ref={scroll}>
          <Tabs.Content value="conversation" forceMount>
            <div className={`pane-width task-grid ${detail.delegations.length ? "has-workers" : ""}`}>
              <div className="conversation-column">
                <HumanActions actions={actions} busy={busy || policyBlocked} onAction={answer} onDeliver={openDelivery} refresh={refresh} openArtifact={openArtifact} />
                <GoalRecord detail={detail} openArtifact={openArtifact} openDelivery={openDelivery} openNotes={() => setModal({ kind: "notes" })} openWorkspace={() => setModal({ kind: "workspaces" })} />
                <Conversation detail={detail} events={events} openArtifact={openArtifact} openDelivery={openDelivery} openRun={openRun} />
                {!isReadOnly && hasCodeChanges && task.status === "delivered" && !active && !arranging && (
                  <div className="completion">
                    <span>{unfinished ? "阶段成果已保存，仍有未完事项。" : "代码改动已保存，可查看 Diff / 合并，或继续沟通。"}</span>
                    {unfinished ? (
                      <Button onClick={() => focusDraft.current()}>继续推进</Button>
                    ) : (
                      <div className="inline-actions">
                        <Button onClick={() => openDelivery(task.current_deliverable_id)}>查看代码改动</Button>
                        <Button disabled={policyBlocked || busy} onClick={() => manipulate(() => api(path + "/complete", {}), "任务已标记完成")}>
                          <Check size={15} />
                          标记完成
                        </Button>
                      </div>
                    )}
                  </div>
                )}
              </div>
              <Collaboration detail={detail} openRun={openRun} openDelivery={openDelivery} />
            </div>
          </Tabs.Content>
          <Tabs.Content value="deliverables">
            <div className="pane-width listing">
              <Deliveries detail={detail} selectedId={deliveryId} openArtifact={openArtifact} openDelivery={openDelivery} integrate={integrate} busy={busy || policyBlocked} refresh={refresh} />
            </div>
          </Tabs.Content>
          <Tabs.Content value="activity">
            <div className="pane-width listing">
              <ActivityLog detail={detail} events={events} openRun={openRun} openArtifact={openArtifact} />
            </div>
          </Tabs.Content>
        </div>
      </Tabs.Root>
      <div className="composer-dock">
        <div className="pane-width">
          <FollowupComposer
            task={task}
            runCount={runs.length}
            profiles={profiles}
            patch={patch}
            changeOptions={setPatch}
            clearOptions={clearPatch}
            replacesRun={ownerActive}
            disabled={policyBlocked || busy}
            notify={notify}
            canDeepDive={canDeepDive}
            onSent={() => {
              switchTab("conversation");
              void refresh();
            }}
            focusRef={(focus) => {
              focusDraft.current = focus;
            }}
          />
        </div>
      </div>
      {modal?.kind === "artifact" && (
        <ArtifactDialog
          key={modal.refPath}
          title={modal.title}
          refPath={modal.refPath}
          onClose={close}
          delivery={detail.deliverables.find((d) => d.diff_ref === modal.refPath)}
        />
      )}
      {modal?.kind === "run" && <RunDialog run={runs.find((run) => run.id === modal.run.id) || modal.run} close={close} />}
      {modal?.kind === "goal" && (
        <Dialog title="完整任务目标" onClose={close}>
          <p className="goal-full">{task.goal}</p>
        </Dialog>
      )}
      {modal?.kind === "workspaces" && <WorkspaceDetails taskId={task.id} onClose={close} />}
      {modal?.kind === "notes" && (
        <NotesDialog
          taskId={taskId}
          goal={detail.goal_state}
          close={close}
          onSaved={() => {
            close();
            void refresh();
            notify("目标补充已保存");
          }}
        />
      )}
      {modal?.kind === "resume" && (
        <ResumeDialog
          detail={detail}
          options={{ ...baseOptions(task), ...task.current_execution_options }}
          patch={patch}
          profiles={profiles}
          recovery={recovery}
          notify={notify}
          close={close}
          started={() => {
            close();
            clearPatch();
            switchTab("conversation");
            void refresh();
          }}
        />
      )}
    </section>
  );
}
