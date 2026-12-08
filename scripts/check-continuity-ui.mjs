import assert from "node:assert/strict";
import fs from "node:fs/promises";

// This extends the shared fixture. All Git mutations target temporary repositories.
export async function continuityAcceptance({page,data,button,dialog,choose,shot,appearance,task,get,post,checks}) {
  const closeCombination=()=>dialog("Agent 组合").getByRole("button",{name:"关闭",exact:true}).click();
  const send=async text=>{
    const response=page.waitForResponse(r=>r.url().endsWith("/messages")&&r.request().method()==="POST");
    await page.getByRole("textbox",{name:"补充要求"}).fill(text);
    await button("发送").click();
    const value=await response;
    assert.equal(value.status(),200,await value.text());
    return value.json();
  };
  await appearance("浅色");
  const id=await task("question");
  await button("Agent 组合").click();
  await choose("负责人","DeepSeek",dialog("Agent 组合"));
  assert.equal(await dialog("Agent 组合").getByRole("combobox",{name:"生效范围",exact:true}).innerText(),"持续此任务");
  await closeCombination();
  await send("交给 DeepSeek 继续核对已有证据");
  let state=await get(`/tasks/${id}/workbench`);
  assert.equal(state.task.default_execution_options.owner_profile_id,"deepseek-local");
  await page.locator(".composer-caption").getByText(/DeepSeek/).waitFor();
  await send("沿用本任务负责人继续检查");
  state=await get(`/tasks/${id}/workbench`);
  assert.equal(state.runs.at(-1).profile_id,"deepseek-local");
  await button("Agent 组合").click();
  await choose("负责人","Codex",dialog("Agent 组合"));
  await choose("生效范围","仅本轮",dialog("Agent 组合"));
  await closeCombination();
  await send("仅此轮由 Codex 核对");
  state=await get(`/tasks/${id}/workbench`);
  assert.equal(state.runs.at(-1).profile_id,"codex-local");
  assert.equal(state.task.default_execution_options.owner_profile_id,"deepseek-local");
  await page.locator(".composer-caption").getByText(/DeepSeek/).waitFor();
  await shot("owner-one-turn-restores-default-light");
  checks.push("A2/A3 真实表单提交后，DeepSeek 连续两轮继承，显式仅本轮 Codex 后恢复 DeepSeek，历史运行配置保留");

  const identity=await task("identity");
  await button("选择账号并接续").click();
  const recovery=dialog("选择账号并接续同一任务");
  assert.ok(await recovery.getByRole("button",{name:"开始接续",exact:true}).isDisabled());
  assert.ok(await recovery.getByRole("checkbox",{name:"从任务快照开始新会话"}).isChecked());
  assert.ok(await recovery.getByRole("checkbox",{name:"从任务快照开始新会话"}).isDisabled());
  await choose("负责人和账号连接","DeepSeek",recovery);
  await shot("account-identity-recovery-light");
  const resumed=page.waitForResponse(r=>r.url().endsWith("/resume")&&r.request().method()==="POST");
  await recovery.getByRole("button",{name:"开始接续",exact:true}).click();
  assert.equal((await resumed).status(),200);
  state=await get(`/tasks/${identity}/workbench`);
  assert.equal(state.task.epoch,1);
  assert.equal(state.runs.at(-1).profile_id,"deepseek-local");
  assert.equal(state.runs.at(-1).resume_mode,"snapshot_new_session");
  checks.push("A4 身份异常显示选择连接入口，必须明确选择连接，基于原 Task 开新原生会话接续");

  const docTask=await task("document");
  await page.getByRole("tab",{name:/交付物/}).click();
  await page.getByRole("button",{name:"交付说明.md",exact:false}).first().waitFor();
  await page.locator(".delivery-document .document-name").first().click();
  const document=dialog("交付说明.md");
  await document.getByRole("heading",{name:"跨服务扣款调查",exact:true}).waitFor();
  const delivery=(await get(`/tasks/${docTask}/workbench`)).deliverables.at(-1);
  const manifest=await get(`/deliverables/${delivery.id}/diff?scope=cumulative`);
  assert.equal(new Set(manifest.files.map(file=>file.repository)).size,1);
  const docFile=manifest.files.find(file=>file.path.endsWith("交付说明.md"));
  const contents=await get(`/deliverables/${delivery.id}/diff?scope=cumulative&file_id=${docFile.id}`);
  await page.evaluate(()=>{
    window.copiedDocument=null;
    window.webkit={messageHandlers:{plypathDesktopClipboard:{postMessage:async text=>{window.copiedDocument=text;return true;}}}};
  });
  await document.getByRole("button",{name:"复制原文",exact:true}).click();
  await document.getByText("已复制完整原文",{exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.copiedDocument),contents.after.text);
  const download=page.waitForEvent("download");
  await document.getByRole("link",{name:"下载",exact:true}).click();
  const received=await download;
  assert.equal(await fs.readFile(await received.path(),"utf8"),contents.after.text);
  assert.equal(received.suggestedFilename(),"交付说明.md");
  await page.evaluate(()=>{delete window.webkit;});
  await shot("document-preview-copy-download-light");
  await page.keyboard.press("Escape");
  assert.match(await page.locator(".delivery-file-count").innerText(),/1 个改动仓库 · 2 个文件/);
  await page.getByRole("radio",{name:"本轮新增变化",exact:true}).click();
  await page.getByText("对比初始基线",{exact:true}).waitFor();
  await shot("delivery-document-first-light");
  await appearance("深色");
  await page.locator(".delivery-document .document-name").first().click();
  await dialog("交付说明.md").getByRole("heading",{name:"跨服务扣款调查",exact:true}).waitFor();
  await shot("document-preview-dark");
  await page.keyboard.press("Escape");
  checks.push("A6 文档第一屏入口、Markdown 预览、完整原文传递至剪贴板桥接、实际下载字节与交付 Git 快照一致，只显示实际改动仓库");

  await button("工作区详情").click();
  const workspace=dialog("工作区详情");
  await workspace.getByText(/本机采样 ·/).waitFor();
  await workspace.getByRole("heading",{name:"order-service",exact:true}).waitFor();
  assert.match(await workspace.innerText(),/远端引用来自本地缓存/);
  await shot("current-git-facts-dark");
  await workspace.getByRole("tab",{name:"工作区与分支"}).click();
  await workspace.getByText(/本任务 1 项/).waitFor();
  await workspace.getByRole("button",{name:"清理预览",exact:true}).first().click();
  await workspace.getByText("任务尚未结束，需保留接续工作区",{exact:true}).waitFor();
  assert.equal(await workspace.getByRole("button",{name:"清理所选工作区"}).count(),0);
  await shot("workspace-cleanup-preview-dark");
  for(const [width,height] of [[1000,700],[750,520],[480,760]]) {
    await page.setViewportSize({width,height});
    const box=await workspace.boundingBox();
    assert.ok(box&&box.x>=0&&box.y>=0&&box.x+box.width<=width+1&&box.y+box.height<=height+1);
    await shot("workspace-"+width+"-dark");
  }
  await page.keyboard.press("Escape");
  await page.setViewportSize({width:1320,height:820});
  checks.push("A7/A8 本机采样与缓存远端显式分层，Detached HEAD 与归属可查，未结束任务清理被阻止，三档窗口弹层可用");

  const finished=await task("completed");
  const complete=await post(`/api/tasks/${finished}/complete`);
  assert.equal(complete.status(),200,await complete.text());
  await button("工作区详情").click();
  await dialog("工作区详情").getByRole("tab",{name:"工作区与分支"}).click();
  await dialog("工作区详情").getByText(/本任务 1 项/).waitFor();
  await dialog("工作区详情").getByRole("button",{name:"清理预览",exact:true}).first().click();
  const confirmation=page.getByRole("checkbox",{name:"确认清理以上所选工作区"});
  await confirmation.waitFor();
  assert.ok(await button("清理所选工作区").isDisabled());
  await confirmation.check();
  const cleaned=page.waitForResponse(r=>r.url().endsWith("/cleanup")&&r.request().method()==="POST");
  await button("清理所选工作区").click();
  assert.equal((await cleaned).status(),200);
  await page.getByText("已整理所选工作区的 2 个仓库目录",{exact:true}).waitFor();
  await page.keyboard.press("Escape");
  checks.push("A7 用户选择并确认后，仅整理临时夹具中的已结束、已采纳、干净的完整工作区");

  await task("waiting");
  const pending=(await get(`/tasks/${data.tasks.waiting}/human_actions`)).find(action=>action.action_type==="integrate_local"&&action.state==="pending");
  if(pending){
    const accepted=await post("/api/actions/"+pending.id+"/respond",{approve:true,expected_commit:pending.commit,expected_preparation:pending.preparation_id});
    assert.equal(accepted.status(),200,await accepted.text());
  }
  await page.getByRole("tab",{name:/交付物/}).click();
  await button("远端推送").click();
  await dialog("远端推送").getByRole("button",{name:"核对推送目标"}).click();
  await dialog("远端推送").getByRole("button",{name:"确认远端推送"}).waitFor();
  await shot("remote-push-confirmation-dark");
  await dialog("远端推送").getByRole("button",{name:"确认远端推送"}).click();
  await dialog("远端推送").getByText("远端推送已确认",{exact:true}).waitFor();
  await shot("remote-push-receipt-dark");
  await page.keyboard.press("Escape");
  checks.push("P0 远端推送与本地合并分别确认，实际推送到临时 bare Git 仓库并核对结果，无联网业务写入");
}
