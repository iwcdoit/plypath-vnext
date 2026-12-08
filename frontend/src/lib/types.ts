export type Priority = "quick_triage" | "investigate" | "balanced" | "exec_plan" | "systemic" | "fastest_reliable" | "thorough";
export type Speed = "native" | "standard" | "fast";
export type WorkMode = "isolated_write" | "read_only";
export type Assignment = { profile_id: string; responsibility: string; requirement: "preferred" | "required" };
export type Options = {
  owner_profile_id?: string;
  priority?: Priority;
  collaboration_preference?: "on_demand" | "never";
  preferred_collaborator?: string | null;
  collaborator_profiles?: string[] | null;
  collaborator_models?: Record<string, string> | null;
  collaborator_selection?: "auto" | "preferred" | "restricted";
  owner_responsibility?: string;
  assignments?: Assignment[];
  max_parallel_delegations?: number | null;
  model?: string | null;
  reasoning_effort?: string | null;
  owner_speed?: Speed;
  scope?: "task" | "this_turn";
};
export type Preset = { id: string; name: string; revision: number; execution_options: Options };
export type Model = { id: string; name: string; fast?: boolean | null; reasoning_unknown?: boolean; reasoning_efforts?: string[]; default_reasoning_effort?: string };
export type Catalog = { models: Model[]; reason?: string | null; source: string };
export type Profile = {
  id: string; adapter: string; executable: string; enabled: boolean; display_name?: string;
  connection_id?: string; connection_name?: string; connection_enabled?: boolean; connection_generation?: number;
  model?: string | null; reasoning_effort?: string | null; runtime_args?: string[] | null;
  model_catalog?: Catalog;
  capability?: { availability?: string; reason?: string; version?: string; account_mode?: string; native_model?: { model: string; reasoningEffort?: string } };
};
export type Runtime = { id: string; name: string; installed: boolean; executable?: string; protocol: string; capability?: Profile["capability"] };
export type Connection = {
  id: string; runtime_id: string; name: string; mode: "native" | "isolated" | "external"; enabled: boolean;
  config_dir?: string; billing_mode?: string;
  status?: { authenticated?: string; email?: string; plan?: string; limits?: Record<string,{ usedPercent?: number; windowDurationMins?: number }>; message?: string };
  native_login?: { state: string; method?: string; message?: string; login_url?: string; user_code?: string };
};
export type Repository = { name: string; path: string; branch?: string; target_branch?: string; base_commit?: string; commit?: string; expected_head?: string; changed_files?: string[]; state?: string; error?: string; prepared_commit?:string; merge_state?:string; conflict_files?:string[]; preparation_path?:string; message?:string };
export type Project = { id: string; name: string; root_path: string; repositories?: Repository[] };
export type Discovery = { kind: string; repositories?: Repository[] };
export type Criterion = { id: string; title: string; evidence_refs?: string[] };
export type PendingWork = Criterion & { required: boolean; state: "open" | "blocked" | "resolved" };
export type GoalRecord = {
  revision: number; objective: string; progress: string; user_notes: string; decisions: string[];
  acceptance: Criterion[]; pending_work: PendingWork[]; next_steps: string[]; artifact_ref?: string;
  updated_at?:string; source?:string;
  code_state?: {sampled_at:string;repositories:{name:string;head?:string;dirty?:boolean;branch?:string}[]};
  history?: {revision:number;epoch:number;source:string;created_at:string;artifact_ref:string}[];
};
export type Task = {
  id: string; project_id: string; goal: string; status: string; epoch: number; revision: number;
  created_at: string; current_owner: string; owner_speed?: Speed; workspace_mode: WorkMode;
  max_runs: number; max_parallel: number; max_parallel_delegations?: number; allow_account_balance: boolean;
  require_integration: boolean; policy_revision?: number; current_deliverable_id?: string;
  completion?: {deliverable_id:string};
  active_run_ids?: string[]; pending_action_ids?: string[]; outcome_state?: string; target_branch?: string;
  continuation?: {state:"evaluating"|"scheduled"|"waiting_user"|"budget_exhausted"|"stalled";reason?:string;run_id?:string}|null;
  current_execution_options?: Options; default_execution_options?: Options; preferred_collaborator?: string;
  collaboration_preference?: Options["collaboration_preference"]; goal_state?: GoalRecord; repositories?: Repository[];
};
export type Usage = { input_tokens?: number | null; output_tokens?: number | null; cache_read_tokens?: number | null; reported_cost?: number | null; currency?: string | null };
export type Run = {
  id: string; task_id: string; epoch: number; purpose: "owner" | "collaborator"; profile_id: string;
  state: string; profile_snapshot?: Profile; account_snapshot?: { name?: string; status?: { email?: string | null } | null };
  execution_options?: Options; execution_scope?: Options["scope"]; workspace_mode?: WorkMode; speed_mode?: Speed; error?: string; message?: string;
  requested_model?: string; requested_reasoning_effort?: string;
  effective_configuration?: { model?: string; service_tier?: string };
  native_model_hint?: { model: string; reasoningEffort?: string }; native_version?: string;
  resume_mode?: string; started_at?: string; ended_at?: string; queued_at?: string; usage?: Usage;
  cancel_requested?: boolean; raw_events_ref?: string;
};
export type Attachment = {id:string;task_id?:string;filename:string;mime_type:string;size:number;checksum:string;created_at:string;available?:boolean};
export type Message = { id: string; role: string; epoch: number; text: string; created_at: string;attachment_ids?:string[] };
export type Delivery = {
  id: string; run_id: string; epoch: number; partial: boolean; commit: string; changed_files: string[];
  summary: string; summary_ref: string; diff_ref: string; created_at: string; repositories?: Repository[];
  verification: Record<string, string>; user_accepted_at?: string; unresolved_constraints?: Assignment[]; outstanding_work?: PendingWork[];
  goal_review?: { revision: number; objective: string; criteria: Criterion[]; decisions: string[]; checkpoint_ref?: string };
};
export type DiffScope = "round" | "cumulative";
export type DiffFile = {id:number;path:string;old_path:string;status:string;commit:string;repository:string;document:boolean};
export type DiffManifest = {version:string;previous_epoch?:number;files:DiffFile[]};
export type DiffSide = {text:string|null;size:number;exists:boolean;reason?:string};
export type DiffContents = {path:string;status:string;base:string;commit:string;before:DiffSide;after:DiffSide};
export type Delegation = {
  id: string; epoch: number; target_profile: string; worker_run_id: string; state: string; disposition?: string;
  disposition_reason?: string; created_at: string; deliverable_id?: string; request: { objective: string; workspace_mode: WorkMode };
};
export type Action = {
  id: string; epoch: number; kind: string; state: string; commit: string; target_branch: string; deliverable_id?: string;
  message?: string; manual_command?: string; repositories?: Repository[]; native_tool?: { title?: string };
  options?: { optionId: string; kind: string; name: string }[];
  preparation_id?:string;prepared_commit?:string;merge_state?:string;conflict_files?:string[];preparation_path?:string;
  validation?:{status:string;command:string[];raw_output_ref:string;commits:Record<string,string>};
  repository?:string;remote?:string;destination?:string;remote_checked_at?:string;expected_remote_head?:string;output_ref?:string;
};
export type Evidence = { id: string; deliverable_id: string; kind: string; source: string; state: string; command?: string[]; project_commit?: string; raw_output_ref?: string; exit_code?: number };
export type TaskEvent = {
  seq: number; event_id: string; task_id: string; run_id?: string; instruction_epoch: number; kind: string; ts: string;
  payload: { text?: string; item_id?: string; phase?: string; reason?: string; [key: string]: unknown };
};
export type Detail = {
  task: Task; goal_state: GoalRecord; messages: Message[]; runs: Run[]; delegations: Delegation[];
  deliverables: Delivery[]; human_actions: Action[]; evidence: Evidence[]; metrics: { first_delivery_run_seconds?: number };
  attachments?:Attachment[];
};
export type NewTaskPreferences = { project_id?:string; execution_options:Options; workspace_mode:WorkMode; max_runs:number; allow_account_balance:boolean; require_integration:boolean };
export type Preferences = { last_task_id?: string; density?: "regular" | "compact"; default_owner_profile_id?: string; new_task?:NewTaskPreferences };
export type Health = { interface_protocol: number; version: string; native_runs_enabled: boolean };
