# Plypath vNext

本目录是独立重写的项目，不继承旧版实现、状态数据库或固定角色流程。
产品依据：docs/reference/architecture-and-acceptance.pdf；实现事实及未验收项以代码和 docs/acceptance.md 为准。

- 原生 Agent 自主决定工程步骤；禁止中央 LLM Router、关键词派活、默认 Reviewer 或强制 Plan。
- SQLite 是唯一任务状态来源。状态更新、revision 和事件在同一事务中提交。
- Task、Run、Delegation、Deliverable、HumanAction 分开；进程退出不能表示已完成或已合并。
- 新指令增加 epoch；旧结果保留，但旧动作不能继续执行。
- 并行写入各自使用 Git worktree，任何合并确认绑定不可变提交和明确目标分支。
- 不把模型自述当作机器证据；未运行的测试标 not_run，未知用量为 null。
- 不读取、复制或保存本机 CLI 认证材料。仅使用其原生登录与配置。
- 本地回归：uv run --extra dev pytest；uv run --extra dev ruff check .。
- Live 测试必须先有明确调用次数及费用授权，和本地回归分开报告。
- 不要默认连接任何外部生产或测试业务 MCP。
