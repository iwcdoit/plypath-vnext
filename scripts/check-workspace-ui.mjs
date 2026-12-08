// Real browser interactions against isolated Git and SQLite. Model execution is disabled.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { reviewAcceptance } from "./check-review-ui.mjs";
import { continuityAcceptance } from "./check-continuity-ui.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const output = path.resolve(root, process.env.PLYPATH_UI_OUTPUT || "artifacts/frontend-acceptance-2026-11-15");
await fs.mkdir(output, { recursive: true });
const { chromium, webkit } = await import(process.env.PLYPATH_PLAYWRIGHT_MODULE || "playwright");
const engines = (process.env.PLYPATH_UI_ENGINES || "chrome,webkit").split(",");
const report = { interface_protocol: 7, model_calls: 0, cases: [] };

async function fixture() {
  const python = path.join(root, ".venv", "bin", "python");
  const server = spawn(python, ["-u", "scripts/ui_acceptance_fixture.py"], {
    cwd: root, env: { ...process.env, PYTHONPATH: root }, stdio: ["ignore", "pipe", "inherit"],
  });
  const lines = createInterface({ input: server.stdout });
  const start = await Promise.race([once(lines, "line"), once(server, "exit").then(() => { throw new Error("UI fixture exited"); })]);
  const data = JSON.parse(start[0]);
  const origin = `http://127.0.0.1:${data.port}`;
  for (let attempt = 0; attempt < 70; attempt++) {
    try {
      const health = await (await fetch(origin + "/api/health")).json();
      assert.equal(health.interface_protocol, 7);
      assert.equal(health.native_runs_enabled, false);
      return { server, origin, data };
    } catch (error) {
      if (error.code === "ERR_ASSERTION") throw error;
      await new Promise(resolve => setTimeout(resolve, 100));
    }
  }
  server.kill("SIGTERM");
  throw new Error("UI fixture not ready");
}

async function verify(engine) {
  const {server,origin,data}=await fixture();
  let browser;
  const checks=[];
  const failures=[];
  const shots=[];
  try {
    browser=await (engine==="webkit" ? webkit : chromium).launch(engine==="chrome"?{channel:"chrome"}:{});
    const context=await browser.newContext({viewport:{width:1320,height:820}});
    const page=await context.newPage();
    page.setDefaultTimeout(9000);
    page.on("pageerror", error=>failures.push(error.message));
    page.on("console", message=>{
      if(message.type()==="error" && /aria-hidden/i.test(message.text())) failures.push(message.text());
    });
    await page.addInitScript(()=>{
      window.cspViolations=[];
      window.captureStyleViolations=0;
      document.addEventListener("securitypolicyviolation", event=>{
        // WebKit Playwright temporarily inserts a stylesheet when capturing an image.
        if(window.capturing && !event.sourceFile && event.lineNumber===5 &&
          event.blockedURI==="inline" && event.violatedDirective==="style-src-elem") {
          window.captureStyleViolations++;
        } else {
          window.cspViolations.push({directive:event.violatedDirective,source:event.sourceFile,line:event.lineNumber});
        }
      });
    });
    const get=async url=>(await page.request.get(origin+"/api"+url)).json();
    const post=async (url,body={},method="POST")=>page.request.fetch(origin+url,{method,data:body,headers:{"X-Plypath-Request":"1"}});
    const button=(name)=>page.getByRole("button",{name,exact:true});
    const dialog=(name)=>page.getByRole("dialog",{name,exact:true});
    const choose=async (field, option, within=page)=>{
      await within.getByRole("combobox",{name:field,exact:true}).click();
      await page.getByRole("option",{name:option,exact:typeof option==="string"}).click();
    };
    const shot=async name=>{
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"Page overflows horizontally");
      const file=engine+"-"+name+".png";
      await page.evaluate(()=>{window.capturing=true;});
      await page.screenshot({path:path.join(output,file),animations:"disabled"});
      await page.evaluate(async()=>{await new Promise(requestAnimationFrame);window.capturing=false;});
      shots.push(file);
    };
    async function appearance(value) {
      await button("界面设置").click();
      await choose("外观",value,dialog("界面设置"));
      await dialog("界面设置").getByRole("button",{name:"完成",exact:true}).click();
    }
    await page.goto(origin);
    await page.getByText("仅查看 · 模型已关闭",{exact:true}).waitFor();
    const seeded=await get("/tasks");
    async function task(scene) {
      const row=seeded.find(item=>item.id===data.tasks[scene]);
      assert.ok(row);
      if(await button("显示任务列表").isVisible() && !(await page.locator(".sidebar.sidebar-open").count())) await button("显示任务列表").click();
      const search=page.getByRole("searchbox",{name:"搜索任务"});
      await search.fill(row.goal);
      await page.locator(`[data-task="${row.id}"]`).click();
      await page.locator("#task-title").waitFor();
      await search.fill("");
      return row.id;
    }
    if(process.env.PLYPATH_UI_SECTION==="continuity") {
      await continuityAcceptance({page,data,button,dialog,choose,shot,appearance,task,get,post,checks});
      assert.deepEqual(failures,[]);
      assert.deepEqual(await page.evaluate(()=>window.cspViolations),[]);
      return {engine,checks,shots,violations:failures};
    }
    assert.equal(await page.locator(".project-group").count(),2);
    await choose("筛选项目","开发工具 · 界面样例");
    assert.equal(await page.locator(".project-group").count(),1);
    await button("显示其余 4 个任务").click();
    assert.equal(await page.locator(".task-link").count(),12);
    await choose("筛选项目","全部项目");
    checks.push("按项目分组、筛选及展开其余任务");
    for(const theme of ["浅色","深色"]){
      const suffix=theme==="浅色"?"light":"dark";
      await appearance(theme);
      await page.getByRole("button",{name:/新建任务/}).click();
      await page.getByRole("textbox",{name:"工程目标"}).waitFor();
      await shot("new-"+suffix);
      for(const scene of ["completed","followup","parallel","waiting","unfinished","partial","failed"]){
        await task(scene);
        await shot(scene+"-"+suffix);
      }
    }
    checks.push("深浅主题分别检查新建、已交付、继续沟通、并行、待确认、未完事项、部分成果和失败");
    await page.getByRole("button",{name:/新建任务/}).click();
    await button("Agent 组合").click();
    const combination=dialog("Agent 组合");
    const mode=name=>combination.getByRole("radio",{name,exact:true});
    const closeCombination=()=>combination.getByRole("button",{name:"关闭",exact:true}).click();
    assert.equal(await mode("按需协作").getAttribute("aria-checked"),"true");
    assert.equal(await combination.getByRole("button",{name:"设置负责人模型"}).count(),0);
    assert.equal(await combination.getByRole("combobox",{name:"协作者范围"}).isVisible(),false);
    await choose("负责人","Codex",combination);
    await shot("agent-combination-dark");
    await closeCombination();
    await button("模型配置").click();
    await choose("负责人模型","Fixture Low",dialog("模型配置"));
    assert.equal(await dialog("模型配置").getByRole("combobox",{name:"推理强度",exact:true}).innerText(),"low");
    await choose("负责人模型",/GPT-6.1 Terra/i,dialog("模型配置"));
    await choose("推理强度","high",dialog("模型配置"));
    await choose("原生加速","Fast",dialog("模型配置"));
    await shot("model-owner-dark");
    await dialog("模型配置").getByRole("tab",{name:/协作者/}).click();
    await choose("要配置的协作者","DeepSeek",dialog("模型配置"));
    await button("输入模型 ID").click();
    await page.getByRole("textbox",{name:"模型 ID",exact:true}).fill("deepseek-flash");
    await button("选用").click();
    assert.match(await dialog("模型配置").getByRole("combobox",{name:"协作者模型"}).innerText(),/deepseek-flash/);
    await shot("model-collaborator-dark");
    await page.setViewportSize({width:750,height:520});
    const modelBounds=await dialog("模型配置").boundingBox();
    assert.ok(modelBounds&&modelBounds.x>=0&&modelBounds.y>=0&&modelBounds.x+modelBounds.width<=751&&modelBounds.y+modelBounds.height<=521);
    await shot("model-750");
    await page.setViewportSize({width:1320,height:820});
    await page.keyboard.press("Escape");
    await button("执行目标").click();
    await page.getByRole("radio",{name:"系统性",exact:true}).click();
    await page.getByText("生效范围",{exact:true}).click();
    await choose("生效范围","持续此任务",dialog("执行目标"));
    await shot("systemic-dark");
    await page.keyboard.press("Escape");
    await button("Agent 组合").click();
    await combination.getByText("协作者与分工",{exact:true}).click();
    assert.equal(await combination.getByRole("combobox",{name:"并行上限"}).innerText(),"2");
    assert.equal(await combination.getByRole("combobox",{name:"协作者范围"}).innerText(),"所有可用协作者");
    await choose("协作者范围","仅限所选协作者",combination);
    await combination.getByText("请至少选择一位协作者。",{exact:true}).waitFor();
    const workerCheck=combination.getByRole("checkbox",{name:"DeepSeek",exact:true});
    await workerCheck.check();
    await choose("并行上限","3",combination);
    await choose("首选协作者","DeepSeek",combination);
    await combination.getByRole("textbox",{name:"负责人职责"}).fill("核对跨仓库行为并汇总证据");
    await mode("独立执行").click();
    assert.equal(await mode("独立执行").getAttribute("aria-checked"),"true");
    assert.ok(await workerCheck.isChecked());
    assert.equal(await combination.getByRole("combobox",{name:"首选协作者"}).innerText(),"DeepSeek");
    await mode("按需协作").click();
    await shot("agent-combination-expanded-dark");
    await combination.getByText("指定分工",{exact:true}).click();
    await button("添加分工").click();
    await combination.getByRole("textbox",{name:"分工 1 内容"}).fill("复核订单状态与账户记录");
    await choose("分工 1 约束","必须",combination);
    assert.ok(await mode("独立执行").isDisabled());
    await page.setViewportSize({width:750,height:520});
    const scroll=combination.locator(".popover-body");
    const heading=combination.locator(".popover-header");
    await page.waitForFunction(()=>{
      const box=document.querySelector('[role="dialog"].combination-popover')?.getBoundingClientRect();
      return box && box.x>=0 && box.y>=0 && box.right<=innerWidth+1 && box.bottom<=innerHeight+1;
    });
    await scroll.evaluate(element=>{element.scrollTop=0;});
    const box=await combination.boundingBox();
    assert.ok(box && box.x>=0 && box.y>=0 && box.x+box.width<=751 && box.y+box.height<=521,JSON.stringify(box));
    const headingBefore=await heading.boundingBox();
    const offset=await scroll.evaluate(element=>{element.scrollTop=element.scrollHeight;return element.scrollTop;});
    assert.ok(offset>0);
    assert.deepEqual(await heading.boundingBox(),headingBefore);
    await shot("agent-combination-750");
    await page.setViewportSize({width:1320,height:820});
    await page.getByText("偏好组合",{exact:true}).click();
    await button("保存当前组合").click();
    await page.getByRole("textbox",{name:"组合名称"}).fill("跨仓库核对");
    await button("保存组合").click();
    await page.getByText("偏好组合已保存",{exact:true}).waitFor();
    const preset=(await get("/presets")).find(item=>item.name==="跨仓库核对");
    assert.equal(preset.execution_options.collaborator_models["deepseek-local"],"deepseek-flash");
    assert.equal(preset.execution_options.priority,"systemic");
    assert.deepEqual(preset.execution_options.collaborator_profiles,["deepseek-local"]);
    assert.deepEqual(preset.execution_options.assignments,[{
      profile_id:"deepseek-local",requirement:"required",responsibility:"复核订单状态与账户记录",
    }]);
    const legacy=await post("/api/presets/legacy-range",{
      id:"legacy-range",name:"已有优先名单",expected_revision:0,execution_options:{
        owner_profile_id:"deepseek-local",collaborator_selection:"preferred",collaborator_profiles:["codex-local"],
      },
    },"PUT");
    assert.equal(legacy.status(),200);
    await button("Agent 组合").click();
    await combination.getByText("偏好组合",{exact:true}).click();
    await button("已有优先名单").click();
    assert.doesNotMatch(await button("模型配置").innerText(),/Terra|Fast/);
    await button("Agent 组合").click();
    await combination.getByText("协作者与分工",{exact:true}).click();
    assert.equal(await combination.getByRole("combobox",{name:"协作者范围"}).innerText(),"所有可用协作者");
    assert.ok(await combination.getByRole("group",{name:"已保存的优先名单"}).getByRole("checkbox",{name:"Codex",exact:true}).isChecked());
    await combination.getByText("偏好组合",{exact:true}).click();
    await button("跨仓库核对").click();
    assert.match(await button("模型配置").innerText(),/Terra/);
    checks.push("协作方式和候选范围独立，指定分工和首选可保存，已有优先名单兼容，窄窗口内滚动时标题固定");
    await page.getByRole("textbox",{name:"工程目标"}).fill("核对跨仓库配置如何随任务接续");
    await page.getByRole("textbox",{name:"工程目标"}).press("Meta+Enter");
    assert.equal(await page.getByRole("textbox",{name:"工程目标"}).inputValue(),"核对跨仓库配置如何随任务接续\n");
    await page.getByRole("textbox",{name:"工程目标"}).press("Shift+Enter");
    assert.equal(await page.getByRole("textbox",{name:"工程目标"}).inputValue(),"核对跨仓库配置如何随任务接续\n\n");
    const createdResponse=page.waitForResponse(r=>r.url().endsWith("/api/tasks")&&r.request().method()==="POST");
    await page.getByRole("textbox",{name:"工程目标"}).press("Enter");
    const created=await(await createdResponse).json();
    assert.equal(created.current_execution_options.model,"gpt-6.1-terra");
    assert.equal(created.current_execution_options.reasoning_effort,"high");
    assert.equal(created.current_execution_options.owner_speed,"fast");
    assert.equal(created.current_execution_options.collaborator_selection,"restricted");
    assert.equal(created.current_execution_options.preferred_collaborator,"deepseek-local");
    assert.equal(created.current_execution_options.max_parallel_delegations,3);
    assert.equal(created.current_execution_options.owner_responsibility,"核对跨仓库行为并汇总证据");
    assert.equal(created.goal_state.source,"initial_goal");
    assert.equal((await get(`/tasks/${created.id}/runs`)).length,1);
    checks.push("新建任务 Enter 提交，Command+Enter 和 Shift+Enter 换行");
    await task("document");
    await page.getByText("已用 1 / 1 次运行。",{exact:false}).waitFor();
    const budgetDraft=page.getByRole("textbox",{name:"补充要求"});
    await budgetDraft.fill("额度用尽时应留在草稿");
    assert.ok(await button("发送").isDisabled());
    assert.equal(await budgetDraft.inputValue(),"额度用尽时应留在草稿");
    assert.equal((await get(`/tasks/${data.tasks.document}/runs`)).length,1);
    await page.locator(".current-run-config").waitFor();
    await shot("budget-exhausted-light");
    await button("仅调整上限").click();
    await dialog("任务设置").getByRole("button",{name:"关闭",exact:true}).click();
    assert.equal(await budgetDraft.inputValue(),"额度用尽时应留在草稿");
    await button("调整上限并继续").click();
    const budgetDialog=dialog("继续任务");
    assert.ok(await budgetDialog.getByRole("button",{name:"开始接续"}).isDisabled());
    await budgetDialog.getByRole("spinbutton",{name:"任务调用上限"}).fill("2");
    assert.ok(await budgetDialog.getByRole("button",{name:"开始接续"}).isEnabled());
    await budgetDialog.getByRole("button",{name:"取消"}).click();
    checks.push("达到任务调用上限时显示用量、保留未发送草稿、禁止提交并可直接调整；运行配置可见");
    await task("continuation_budget");
    const savedDraft=page.getByRole("textbox",{name:"补充要求"});
    await savedDraft.fill("先调整预算再发送的草稿");
    await page.getByText("任务预算已用尽",{exact:true}).first().waitFor();
    await button("仅调整上限").click();
    await dialog("任务设置").getByRole("spinbutton",{name:"任务调用上限"}).fill("2");
    await dialog("任务设置").getByRole("button",{name:"保存设置"}).click();
    await page.getByText("任务设置已保存",{exact:true}).waitFor();
    assert.equal((await get(`/tasks/${data.tasks.continuation_budget}`)).continuation,null);
    assert.equal((await get(`/tasks/${data.tasks.continuation_budget}/runs`)).length,1);
    assert.equal(await savedDraft.inputValue(),"先调整预算再发送的草稿");
    assert.ok(await button("发送").isEnabled());
    checks.push("单独提高预算后清除耗尽状态并保留草稿，不自动启动运行");
    checks.push("新建任务实际提交负责人模型、协作者模型、推理强度、独立 Fast、系统性与生效范围，组合保存后可读");
    const historical=await task("history");
    assert.equal(await page.locator(".turn").count(),3);
    await button("展开历史轮次").click();
    for(const epoch of [1,2,3]) assert.match(await page.locator(`.turn[data-epoch="${epoch}"] .message-agent`).innerText(),new RegExp(`第 ${epoch} 轮的实际结果`));
    await button("查看本轮回复").click();
    await page.waitForFunction(()=>document.activeElement?.classList.contains("reply-anchor"));
    await page.getByRole("tab",{name:"运行记录",exact:true}).click();
    assert.match(await page.locator(".metrics").innerText(),/300[\s\S]*2 \/ 3/);
    await page.getByRole("tab",{name:"对话",exact:true}).click();
    await page.evaluate(()=>{
      window.statusBefore=document.querySelector(".task-meta .status svg");
      window.statusChanges=0;
      window.statusObserver=new MutationObserver(entries=>window.statusChanges+=entries.length);
      window.statusObserver.observe(document.querySelector(".task-meta .status"),{subtree:true,childList:true,attributes:true,characterData:true});
    });
    await page.waitForTimeout(3150);
    assert.deepEqual(await page.evaluate(()=>{window.statusObserver.disconnect();return [window.statusBefore===document.querySelector(".task-meta .status svg"),window.statusChanges];}),[true,0]);
    checks.push("保存的三轮回复全部可见，已知用量显示 2/3 覆盖，交付状态节点在三次计时周期内保持稳定");
    const before=(await get(`/tasks/${historical}/runs`)).length;
    await button("Agent 组合").click();
    await choose("负责人","Codex",dialog("Agent 组合"));
    await closeCombination();
    await button("模型配置").click();
    await choose("负责人模型",/GPT-6\.1[ -]Sol/i,dialog("模型配置"));
    await dialog("模型配置").getByRole("tab",{name:/协作者/}).click();
    await choose("要配置的协作者","DeepSeek",dialog("模型配置"));
    await button("输入模型 ID").click();
    await page.getByRole("textbox",{name:"模型 ID",exact:true}).fill("deepseek-flash");
    await button("选用").click();
    await page.keyboard.press("Escape");
    assert.equal((await get(`/tasks/${historical}/runs`)).length,before);
    await page.getByRole("textbox",{name:"补充要求"}).fill("接续并使用本轮模型");
    await page.getByRole("textbox",{name:"补充要求"}).press("Meta+Enter");
    assert.equal(await page.getByRole("textbox",{name:"补充要求"}).inputValue(),"接续并使用本轮模型\n");
    const message=page.waitForResponse(r=>r.url().endsWith("/messages")&&r.request().method()==="POST");
    await page.getByRole("textbox",{name:"补充要求"}).press("Enter");
    const updated=await(await message).json();
    assert.equal(updated.id,historical);assert.equal(updated.epoch,4);
    assert.equal(updated.current_execution_options.model,"gpt-6.1-sol");
    assert.equal(updated.current_execution_options.collaborator_models["deepseek-local"],"deepseek-flash");
    assert.equal((await get(`/tasks/${historical}/runs`)).length,before+1);
    checks.push("旧任务修改两类模型时不启动运行，新要求创建下一轮并保留历史");
    const interrupted=await task("failed");
    const first=await get(`/tasks/${interrupted}`);
    await button("继续任务").click();
    const resumeDialog=dialog("继续任务");
    await resumeDialog.getByRole("button",{name:"Agent 组合",exact:true}).click();
    await choose("负责人","Codex",dialog("Agent 组合"));
    await closeCombination();
    await resumeDialog.getByRole("button",{name:"模型配置",exact:true}).click();
    await choose("负责人模型",/GPT-6.1 Terra/i,dialog("模型配置"));
    await dialog("模型配置").getByRole("tab",{name:/协作者/}).click();
    await choose("要配置的协作者","DeepSeek",dialog("模型配置"));
    await button("输入模型 ID").click();
    await page.getByRole("textbox",{name:"模型 ID",exact:true}).fill("deepseek-flash");
    await button("选用").click();
    await page.keyboard.press("Escape");
    await dialog("继续任务").getByRole("checkbox",{name:"从任务快照开始新会话"}).check();
    const resume=page.waitForResponse(r=>r.url().endsWith("/resume")&&r.request().method()==="POST");
    await button("开始接续").click();
    assert.equal((await resume).status(),200);
    const resumed=await get(`/tasks/${interrupted}`);
    assert.equal(resumed.epoch,first.epoch);
    assert.equal(resumed.current_execution_options.model,"gpt-6.1-terra");
    assert.equal(resumed.current_execution_options.collaborator_models["deepseek-local"],"deepseek-flash");
    checks.push("中断任务可在继续任务弹层内换负责人和两类模型，以新会话继续同一轮");
    await task("waiting");
    await page.getByRole("tab",{name:/交付物/}).click();
    await button("查看 Diff").first().click();
    await page.getByLabel("Git Diff").waitFor();
    assert.match(await page.getByLabel("Git Diff").innerText(),/1[\s\S]*2/);
    assert.doesNotMatch(await page.getByLabel("Git Diff").innerText(),/diff --git|@@|new file mode/);
    for(const [width,height] of [[1320,820],[1000,700],[750,520],[480,760]]){
      await page.setViewportSize({width,height});
      const box=await dialog("版本改动").boundingBox();
      assert.ok(box && box.x>=0 && box.y>=0 && box.x+box.width<=width+1 && box.y+box.height<=height+1,JSON.stringify(box));
      if(width===750)await shot("diff-750");
    }
    await page.keyboard.press("Escape");
    await page.setViewportSize({width:1320,height:820});
    await page.getByRole("tab",{name:"对话",exact:true}).click();
    assert.equal(await page.locator(".merge-repository").count(),1);
    assert.match(await page.locator(".merge-repository").innerText(),/order-service/);
    const matched=page.waitForResponse(r=>r.url().endsWith("/respond")&&r.request().method()==="POST");
    await button("确认本地合并").click();
    assert.equal((await matched).status(),200);
    const actions=await get(`/tasks/${data.tasks.waiting}/human_actions`);
    assert.equal(actions[0].state,"executed");
    const permission=await task("permission");
    const permitted=page.waitForResponse(r=>r.url().endsWith("/permission")&&r.request().method()==="POST");
    await button("允许本次").click();
    assert.equal((await permitted).status(),200);
    assert.ok(permission);
    checks.push("交付 Diff 及本地 Git 合并确认，原生权限单次响应，四档窗口浮层边界");
    await task("long");
    await page.locator(".tool-trace > summary").click();
    const tools=page.locator(".tool-trace .tool-result");
    await tools.first().waitFor();
    assert.equal(await tools.count(),30);
    await page.getByRole("button",{name:/再显示 30 条/}).click();
    assert.equal(await tools.count(),60);
    const composer=page.getByRole("textbox",{name:"补充要求"});
    await composer.fill("需要保留这份草稿和光标");
    await composer.focus();
    await page.evaluate(()=>{
      const input=document.querySelector('[aria-label="补充要求"]');
      input.setSelectionRange(3,7);
      const pane=document.querySelector(".task-scroll");
      pane.scrollTop=500;
      window.reading={input,pane,top:pane.scrollTop,round:document.querySelector(".turn"),tool:document.querySelector(".tool-result")};
    });
    const burst=await post("/fixture/burst/long");
    assert.ok(burst.ok());
    await page.waitForTimeout(1800);
    const stable=await page.evaluate(()=>({
      input:window.reading.input===document.activeElement,
      select:[window.reading.input.selectionStart,window.reading.input.selectionEnd],
      draft:window.reading.input.value,
      scroll:Math.abs(window.reading.pane.scrollTop-window.reading.top),
      round:window.reading.round===document.querySelector(".turn"),
      tool:window.reading.tool===document.querySelector(".tool-result"),
      trace:document.querySelector(".tool-trace").open,
    }));
    assert.equal(stable.input,true);assert.deepEqual(stable.select,[3,7]);assert.match(stable.draft,/保留/);
    assert.ok(stable.scroll<3,JSON.stringify(stable));assert.equal(stable.round,true);assert.equal(stable.tool,true);assert.equal(stable.trace,true);
    await button("查看 35 条新活动").click();
    assert.match(await tools.first().locator("pre").textContent(),/burst-34/);
    checks.push({event_burst:35,stable});
    await task("unfinished");
    assert.ok(await page.getByText("阶段成果已保存",{exact:true}).count() >= 1);
    await page.locator(".goal-record > summary").click();
    assert.match(await page.locator(".goal-record").innerText(),/崩溃恢复/);
    await button("补充目标或遗漏").click();
    await page.getByRole("textbox",{name:"目标补充",exact:true}).fill("验证现有调用方与崩溃恢复");
    await button("保存补充").click();
    await page.getByText("目标补充已保存",{exact:true}).waitFor();
    await button("继续推进未完事项").click();
    assert.match(await composer.inputValue(),/未完事项/);
    assert.equal((await get(`/tasks/${data.tasks.unfinished}/goal-state`)).user_notes,"验证现有调用方与崩溃恢复");
    checks.push("用户补充目标，未完事项保留且可接续到输入草稿");
    await task("completed");
    if(process.env.PLYPATH_AXE_MODULE){
      const {default:AxeBuilder}=await import(process.env.PLYPATH_AXE_MODULE);
      const result=await new AxeBuilder({page}).withTags(["wcag2a","wcag2aa"]).analyze();
      assert.deepEqual(result.violations.map(v=>({id:v.id,nodes:v.nodes.map(n=>n.target)})),[]);
      checks.push("主要任务界面 WCAG A/AA 自动检查通过");
    }
    await button("Runtime 与账号").click();
    const runtime=dialog("Runtime 与账号");
    await runtime.getByRole("button",{name:/Qoder/}).click();
    await runtime.getByText("尚未发现本地 CLI",{exact:true}).waitFor();
    await runtime.getByRole("button",{name:/Codex/}).first().click();
    await button("连接另一个账号").click();
    await page.getByRole("textbox",{name:"连接名称"}).fill("验收用独立账号");
    await button("创建连接").click();
    await page.getByText("验收用独立账号",{exact:true}).waitFor();
    assert.ok((await get("/connections")).some(c=>c.name==="验收用独立账号"));
    await shot("runtime-dark");
    await page.keyboard.press("Escape");
    checks.push("发现未安装 Runtime，独立账号连接可创建并保留");
    await reviewAcceptance({page,data,button,dialog,choose,shot,appearance,task,get,post,checks});
    await continuityAcceptance({page,data,button,dialog,choose,shot,appearance,task,get,post,checks});
    assert.deepEqual(failures,[]);
    assert.deepEqual(await page.evaluate(()=>window.cspViolations),[]);
    return {engine,checks,shots,violations:failures,screenshot_tool_style_events:await page.evaluate(()=>window.captureStyleViolations)};
  } catch(error) {
    const page=browser?.contexts()[0]?.pages()[0];
    if(page) {
      await page.screenshot({path:path.join(output,engine+"-failure.png")}).catch(()=>{});
      const snapshot=await page.locator("body").ariaSnapshot().catch(()=>String(error));
      await fs.writeFile(path.join(output,engine+"-failure.txt"),snapshot);
    }
    throw error;
  } finally {
    if(browser)await browser.close();
    server.kill("SIGTERM");
    await once(server,"exit");
  }
}

for(const engine of engines) {
  try { report.cases.push(await verify(engine)); }
  catch(error) { report.cases.push({engine,error:error.stack||String(error)});process.exitCode=1; }
  await fs.writeFile(path.join(output,"interaction-results.json"),JSON.stringify(report,null,2));
}
console.log(JSON.stringify(report,null,2));
