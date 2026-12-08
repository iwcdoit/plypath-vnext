# DeepSeek 本地工具与异构协作实测

日期：2026-11-13，Asia/Shanghai。此页是本轮增量验收，上一轮 13 次 Codex 启动保留在 [原验收记录](acceptance.md)。整份 PDF 的发布验收仍未完成。

## 已交付的结果

- DeepSeek Harness 0.2.2-rc.2 接入 Plypath，沿用桌面的原生账户。桌面当前选择 DeepSeek V4.1 Flash 和 Max。5 次 DeepSeek 启动都用了这套配置，4 个原生会话的任务请求日志也记录了 `deepseek-flash` 和 `reasoningEffort: max`。
- 同步 7 个本地 stdio MCP 定义。桌面重启后启动了 6 个已启用的服务，computer-use 沿用原来的停用状态。6 个服务都返回了工具列表，共 18 项。本轮业务查询次数为 0。
- 同步 51 份技能说明及附属资源链接，全部转换为合法的 `codex-` 技能名称；保留 DeepSeek 原生技能和用户设置。本机项目路由也已同步，包括最新的测试账号权限说明。
- DeepSeek 真实加载 `codex-java-architect-style`，调用同步的 Node 工具运行 `nodeRepl.write(6 * 7)`，实际返回 42；真实调用 Plypath MCP 成功。
- 实际尝试写入专用 `.readonly-native-probe` 被 DeepSeek 原生只读沙箱拒绝；在实际分配的工作区核对，文件不存在。
- DeepSeek 原生会话接续成功：同一 session ID、同一 worktree、exit 0、原生 completed 终态。
- Codex → DeepSeek、DeepSeek → Codex 均完成真实独立工作区写入、交付、检查和 `consumed / adopted` 记录。

Codex 桌面专属连接器和后台服务不能通过复制技能说明自动移植。51 份说明不等于 51 项后台能力全部可运行；本轮实际执行了其中的 Java 技能读取和 Node 工具，其余按实际可用性使用，DeepSeek 原生同功能技能优先。没有发出业务数据库或公司日志查询。

## 调用与费用口径

用户允许使用账户现有余额测试。实际原生 CLI 启动 **8 次：DeepSeek 5 次、Codex 3 次**，其中 6 次 succeeded、2 次主动取消。没有运行中的遗留模型进程或排队重试。

启动次数按 CLI 进程统计，涵盖同会话接续和取消的运行。每个进程内的工具循环、重连及原生标题生成可能发出多次请求。已返回的 usage 按运行保存，缺少完整用量或逐项账单的字段保留为 null。

本轮原生日志另记录了 DeepSeek 自动生成会话标题的请求，推理级别为 off。Plypath 已在后续 DeepSeek 无界面运行中停用模型生成标题，保留原生本地标题。最终配置已通过 `dsh --dump-config` 核对，任务模型仍为 Flash 和 Max。

创建及接续任务均可明确授权原生余额计费，默认不授权；没有授权时，不启动钱包模式的 CLI。`any` 协作者筛选也遵守该设置。API Key 计费模式仍被阻止。

## 两个真实修复

| 方向 | 实际工作与交付 | 验证 |
|---|---|---|
| Codex 负责人 → DeepSeek 协作者 | 非 HTTP 程序占用端口时，健康探测抛 HTTPException / BadStatusLine。DeepSeek 用真实 TCP banner 复现，增加异常处理和两项真实端口回归。协作者 df4ae419，负责人采纳交付 9f39f700，本项目整合为 1a03253。 | DeepSeek 工作区 10 项端口测试通过；Codex 负责人环境禁止 loopback bind，端口联合测试受阻。之后对负责人不可变提交归档独立执行同一文件，10 项全部通过。 |
| DeepSeek 负责人 → Codex 协作者 | 同一知识版本重复确认新增重复证据。读取、版本检查、verified 判断和写入移入同一事务，重复确认直接返回。Codex 的 Git 提交被原生权限限制拒绝，Plypath 在退出后将改动 checkpoint 为 5b9d49a；DeepSeek 检查并采纳，补充版本回归，交付 9bfffd0，本项目整合为 be9c43d。 | Codex 定向 37 项通过；DeepSeek 联合知识/版本测试 40 项通过，另用 5 个独立连接验证只生成一条证据、保留已有引用。对不可变交付准备临时公共依赖后，在空 HOME、禁网的应用验证隔离器内再次执行，40 项通过。 |

原生 CLI 的完整回归曾因权限受阻：Codex 协作者为 61 passed / 16 failed，DeepSeek 负责人为 71 passed / 9 failed。没有将它们改成全套通过。最终整合项目在外层研发环境的完整回归为 **95 passed / 0 failed**，ruff 通过；存在一条 Starlette/httpx 弃用警告。

首次调用应用验证器时，使用位于用户 HOME 内的解释器，被其禁止读取 HOME 的策略拒绝，证据原样保留。随后将已安装的公共 Python 依赖准备到临时目录，用系统解释器测试归档内源码；没有激活原项目 editable 路径，没有放开 HOME 或网络权限。

## 发现并修正的交接问题

第一组协作被主动停止，保留为 2 次 cancelled：协作者启动上下文混入了负责人整套操作要求，DeepSeek 因职责混淆等待负责人，没有交付修复。

修复后，子任务只接收完整委托目标、运行身份、工作区和必要材料引用；负责人负责的待采纳结果也只交接给负责人。委托方须把用户对文件、网络和数据访问的限制写入完整子目标。修复后重新启动的一对真实 Agent 完成了端口问题的闭环；没有改写首次被取消的记录。

另修复了长协作说明的换行，并更新静态资源版本。真实页面验证：1280px 桌面和 390px 手机宽度下无横向溢出；DeepSeek 最终回答、采纳记录、Agent 配置、新任务默认不授权余额、接续保留授权状态均已观察。界面检查没有提交新模型任务。

## 在本机查看

```sh
cd <repo-root>
./run.sh --no-agents --port 8879 --data-dir artifacts/real-e2e/2026-11-13-deepseek/state
```

在浏览器打开 <http://127.0.0.1:8879> 即可查看本轮记录。日常使用时，在启动旧版的终端按 Ctrl+C，再执行 `./run.sh`。新建或接续任务时选择 `deepseek-local`，并勾选“允许原生账户余额计费”。模型和推理级别在 DeepSeek 桌面设置中选择。

证据根目录：`artifacts/real-e2e/2026-11-13-deepseek/`，原始数据未提交 Git：

- `summary.json` 保存 8 次启动、采纳关系、模型、推理级别及界面核对结果。
- `native-config-final.json` 保存最终原生配置核对结果。
- `tool-sync-manifest.json`、`tool-list-probes.json`：安全配置清单、18 项实际工具名及零业务调用记录。
- `smoke/`、`native-session-resume/`：技能、Node、原生拒写与同会话接续。
- `codex-owner/`：首次职责混淆及取消，历史保留。
- `codex-owner-after-context-fix/`：修复后的正向委托、实际提交及独立端口验证。
- `deepseek-owner/`：反向委托、采纳、最初受阻及准备依赖后的不可变版本验证。
- `state/artifacts/`：原始 CLI 流、实际命令、输出和交付差异。

本轮补上异构双向委托、本地工具读取和 DeepSeek 原生接续的证据；未执行另一个业务后端、生产/测试业务查询、独立 Reviewer、部署、多轮性能对照或高负载压力测试。
