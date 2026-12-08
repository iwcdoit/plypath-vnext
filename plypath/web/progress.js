// Derived presentation only: never changes task state or schedules work.
const active = new Set(["queued", "starting", "running"]);
const stamp = (value) => (Number.isFinite(Date.parse(value)) ? Date.parse(value) : null);
const clip = (value, length = 180) =>
  String(value || "")
    .replace(/\s+/g, " ")
    .slice(0, length);

export function duration(milliseconds) {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000));
  if (seconds < 60) return `${seconds} 秒`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
  return `${Math.floor(seconds / 3600)} 小时 ${Math.floor(seconds / 60) % 60} 分`;
}

export function describeTool(item = {}) {
  const name = String(item.tool || item.name || item.type || "工具调用");
  const input = item.input || item.arguments || {};
  const command = item.command || input.command || input.cmd;
  if (command || ["bash", "shell", "command_execution"].includes(name))
    return { title: "执行命令", detail: clip(command || name) };
  if (name === "file_change")
    return {
      title: "修改文件",
      detail: clip((item.changes || []).map((change) => change.path).join(" · ")),
    };
  if (["read_file", "read", "Read"].includes(name))
    return { title: "读取文件", detail: clip(input.path || input.file_path || name) };
  if (["grep", "glob", "Grep", "Glob"].includes(name))
    return { title: "搜索项目文件", detail: clip(input.pattern || input.path || name) };
  if (name === "web_search") return { title: "搜索资料", detail: clip(item.query) };
  const server = item.server || (name.startsWith("mcp__") ? name.split("__")[1] : "");
  const method = name.startsWith("mcp__") ? name.split("__").slice(2).join("__") : name;
  const labels = {
    "prod-logs": "生产日志",
    "test-logs": "测试日志",
    "prod-db": "生产数据库",
    "test-db": "测试数据库",
    "demo-orders-db": "演示数据库",
  };
  if (server && labels[server])
    return { title: `查询${labels[server]}`, detail: clip(`${server} · ${method}`) };
  if (server && /log/i.test(server))
    return { title: /prod/i.test(server) ? "查询生产日志" : "查询日志", detail: clip(`${server} · ${method}`) };
  if (server && /(mysql|postgres|sqlite|db|sql)/i.test(server))
    return { title: /prod/i.test(server) ? "查询生产数据库" : "查询数据库", detail: clip(`${server} · ${method}`) };
  if (server) return { title: "调用外部工具", detail: clip(`${server} · ${method}`) };
  return { title: "调用工具", detail: clip(name) };
}

export function collectTools(events, runId) {
  const tools = new Map();
  for (const event of events) {
    if (
      event.run_id !== runId ||
      !["agent.tool_started", "agent.tool_finished"].includes(event.kind)
    )
      continue;
    const item = event.payload?.native_item || {};
    const key = item.callId || item.id || item.tool_use_id || `event-${event.seq}`;
    const previous = tools.get(key);
    if (event.kind === "agent.tool_started") {
      // Codex item.updated can describe an existing call; keep its real start.
      tools.set(key, {
        ...previous,
        id: key,
        item,
        startedAt: previous?.startedAt || event.ts,
        state: previous?.state || "running",
        event,
      });
    } else {
      const failed =
        ["error", "failed"].includes(item.status) ||
        item.isError === true ||
        (typeof item.exit_code === "number" && item.exit_code !== 0);
      tools.set(key, {
        ...previous,
        id: key,
        item: previous?.item || item,
        result: item,
        startedAt: previous?.startedAt || event.ts,
        endedAt: event.ts,
        state: failed ? "failed" : "succeeded",
        event,
      });
    }
  }
  return [...tools.values()];
}

export function taskProgress(detail, now = Date.now()) {
  const { task, runs = [], events = [], deliveries = [] } = detail;
  const currentRuns = runs.filter((run) => run.epoch === task.epoch);
  const owners = currentRuns.filter((run) => run.purpose === "owner");
  const run =
    owners.find((run) => active.has(run.state)) ||
    currentRuns.find((run) => active.has(run.state)) ||
    owners.at(-1) ||
    currentRuns.at(-1);
  const tools = run ? collectTools(events, run.id) : [];
  const pending = tools.filter((tool) => tool.state === "running");
  const latest = events.filter((event) => event.run_id === run?.id).at(-1);
  const lastAt =
    latest?.ts || run?.started_at || run?.queued_at || task.updated_at || task.created_at;
  const end = run && !active.has(run.state) ? (stamp(run.ended_at) ?? now) : now;
  const elapsed = Math.max(
    0,
    end - (stamp(run?.started_at || run?.queued_at || task.created_at) ?? end),
  );
  const quietFor = Math.max(0, now - (stamp(lastAt) ?? now));
  const result = {
    run,
    tools,
    pending,
    lastAt,
    elapsed,
    quietFor,
    finished: tools.filter((tool) => tool.state !== "running").length,
    failed: tools.filter((tool) => tool.state === "failed").length,
    active: Boolean(run && active.has(run.state)),
    tone: "neutral",
    quiet: false,
  };
  const delivery = deliveries.find((item) => item.id === task.current_deliverable_id);
  if (task.status === "completed")
    return {
      ...result,
      title: "任务已结束",
      description: "你已确认结束任务，交付与执行记录已保留。",
      tone: "green",
    };
  if (task.status === "cancelled")
    return {
      ...result,
      title: "任务已停止",
      description: "已停止继续执行。已有记录保留，可查看运行记录。",
    };
  if (task.status === "waiting_human")
    return {
      ...result,
      title: "等待你处理确认",
      description: "Agent 已提交本轮成果。请核对下方待办；尚未确认的操作不会自动执行。",
      tone: "amber",
    };
  if (owners.at(-1)?.state === "quota_blocked" && !owners.some((item) => active.has(item.state))) {
    const activeWorkers = currentRuns.filter(
      (item) => item.purpose === "collaborator" && active.has(item.state),
    ).length;
    return {
      ...result,
      title: "负责人受到额度或速率限制",
      description: activeWorkers
        ? `${activeWorkers} 个协作者仍在运行。结果会继续保存，负责人可在额度恢复后接续。`
        : "已有成果与运行记录已保存。额度恢复后可点击“继续任务”。",
      tone: "amber",
    };
  }
  if (result.active) {
    if (run.state === "queued")
      return {
        ...result,
        title: "等待 Agent 启动",
        description: "本次运行尚未启动；任务还没有完成。",
        tone: "accent",
      };
    if (run.state === "starting")
      return {
        ...result,
        title: "正在准备工作区与 Agent",
        description: "正在检查原生环境并分配工作区；任务还没有完成。",
        tone: "accent",
      };
    const current = pending.at(-1);
    const description = current
      ? describeTool(current.item).detail
      : "暂无新的可见操作，正在等待 Agent 输出。";
    return {
      ...result,
      title: current ? describeTool(current.item).title : "Agent 正在分析与处理",
      description,
      current,
      tone: quietFor >= 120000 ? "amber" : "accent",
      quiet: quietFor >= 120000,
    };
  }
  if (task.status === "delivered" && delivery && !delivery.partial)
    return {
      ...result,
      title: "本轮已交付，等待你验收",
      description: "本轮执行已结束。可查看交付物、继续提要求，或确认任务完成。",
      tone: "green",
    };
  if (task.status === "interrupted" || run?.state === "interrupted")
    return {
      ...result,
      title: "任务已中断",
      description: "本轮未正常结束。已有记录保留，点击“继续任务”可选择接续方式。",
      tone: "amber",
    };
  if (["failed", "quota_blocked"].includes(run?.state))
    return {
      ...result,
      title: run.state === "quota_blocked" ? "运行因额度或速率限制暂停" : "本轮运行失败",
      description: "尚未形成完整交付。请查看错误与运行记录后决定是否继续。",
      tone: "red",
    };
  if (run?.state === "succeeded")
    return {
      ...result,
      title: "运行已结束，正在整理交付",
      description: "尚未记录完整交付；此时不能视为任务完成。",
      tone: "neutral",
    };
  return { ...result, title: "任务等待开始", description: "还没有本轮运行结果。" };
}
