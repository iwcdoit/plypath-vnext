"""Durable continuation using isolated Git repositories; no native model or business MCP."""
import asyncio
import json
from pathlib import Path

import pytest

from plypath.context import compile_context
from plypath.continuity import checkpoint, memory
from plypath.domain import DomainError
from plypath.kernel import Kernel
from plypath.runtime import Runner

from .conftest import start_run


def create(kernel, repo, budget=5):
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project['id'], '按要求完成研发及验证', 'codex-local', max_runs=budget,
                              execution_options={'model': 'gpt-6.1-terra', 'owner_speed': 'fast',
                                                 'priority': 'fastest_reliable'})
    run = kernel.store.list('runs', task_id=task['id'])[0]
    start_run(kernel, run)
    return task, run


def finish(kernel, run, items, *, signal=None, reason=None, change=None):
    goal = memory(kernel, run['task_id'])
    patch = {'expected_revision': goal['revision'], 'pending_work': items}
    if signal:
        patch['continuation'] = signal
    if reason:
        patch['continuation_reason'] = reason
    checkpoint(kernel, run['task_id'], patch, run['id'])
    current_run = kernel.store.get('runs', run['id'])
    workspace = kernel.store.get('worktrees', current_run['worktree_id'])
    if change:
        (Path(workspace['path']) / 'counter.py').write_text(change)
    kernel.set_run_state(run['id'], 'succeeded')
    delivery = kernel.publish(run['id'], '阶段成果，仍有工作需要完成。')
    return delivery


def test_real_round7_goal_can_continue_in_isolated_fixture(kernel, repo):
    import os

    fixture = os.environ.get('PLYPATH_CONTINUATION_FIXTURE')
    if not fixture or not Path(fixture).is_file():
        pytest.skip('未提供本地目标快照夹具（PLYPATH_CONTINUATION_FIXTURE）')
    source = Path(fixture)
    original = json.loads(source.read_text())
    items = original['pending_work']
    assert len(items) >= 6 and any(item['state'] == 'open' and item['required'] for item in items)
    task, run = create(kernel, repo)
    with kernel.store.transaction():
        kernel.store.patch('runs', run['id'], session_ref='native-continuation-fixture')
    finish(kernel, run, items, signal='continue')
    # The writer is still leased: no second owner may be launched.
    assert kernel.advance_continuation(task['id']) is None
    kernel.release_workspace(run['id'])
    next_run = kernel.advance_continuation(task['id'])
    assert next_run['epoch'] == run['epoch']
    assert next_run['auto_continuation_of'] == run['id']
    assert next_run['session_ref'] == 'native-continuation-fixture'
    assert next_run['speed_mode'] == 'fast'
    assert next_run['profile_snapshot']['model'] == 'gpt-6.1-terra'
    assert next_run['execution_options']['priority'] == 'fastest_reliable'
    assert len(kernel.store.list('messages', task_id=task['id'])) == 1
    prompt, _ = compile_context(kernel, next_run)
    assert items[0]['title'] in prompt
    assert kernel.advance_continuation(task['id']) is None
    assert len(kernel.store.list('runs', task_id=task['id'])) == 2


def test_auto_continuation_stops_without_observable_progress(kernel, repo):
    task, run = create(kernel, repo)
    items = [{'id': 'simulation', 'title': '完成模拟接口', 'state': 'open'}]
    finish(kernel, run, items)
    kernel.release_workspace(run['id'])
    auto = kernel.advance_continuation(task['id'])
    start_run(kernel, auto)
    finish(kernel, auto, items, signal='continue')
    kernel.release_workspace(auto['id'])
    assert kernel.advance_continuation(task['id']) is None
    current = kernel.task(task['id'])
    assert current['continuation']['state'] == 'stalled'
    assert len(kernel.store.list('runs', task_id=task['id'])) == 2


def test_work_progress_allows_next_continuation(kernel, repo):
    task, run = create(kernel, repo)
    items = [{'id': 'simulation', 'title': '完成模拟接口'}, {'id': 'testing', 'title': '验证结果'}]
    finish(kernel, run, items, signal='continue')
    kernel.release_workspace(run['id'])
    auto = kernel.advance_continuation(task['id'])
    start_run(kernel, auto)
    finish(kernel, auto, [{**items[0], 'state': 'resolved'}, items[1]], signal='continue',
           change='def increment(value):\n    return value + 2\n')
    kernel.release_workspace(auto['id'])
    assert kernel.advance_continuation(task['id'])['auto_continuation_of'] == auto['id']


def test_wait_user_and_entirely_blocked_work_do_not_relaunch(kernel, repo):
    task, run = create(kernel, repo)
    items = [{'id': 'vpn', 'title': '等待 VPN', 'state': 'blocked'},
             {'id': 'other', 'title': '等待用户授权', 'state': 'open'}]
    finish(kernel, run, items, signal='wait_user', reason='需要你确认测试账号')
    kernel.release_workspace(run['id'])
    assert kernel.advance_continuation(task['id']) is None
    assert kernel.task(task['id'])['continuation']['state'] == 'waiting_user'
    assert kernel.task(task['id'])['continuation']['reason'] == '需要你确认测试账号'
    assert len(kernel.store.list('runs', task_id=task['id'])) == 1


def test_budget_exhaustion_preserves_stage_and_rejects_new_message_atomically(kernel, repo):
    task, run = create(kernel, repo, budget=1)
    finish(kernel, run, [{'id': 'more', 'title': '继续研发'}], signal='continue')
    kernel.release_workspace(run['id'])
    assert kernel.advance_continuation(task['id']) is None
    assert kernel.task(task['id'])['continuation']['state'] == 'budget_exhausted'
    with pytest.raises(DomainError, match='尚未发送'):
        kernel.new_message(task['id'], '新的具体要求', 'budget-rejected')
    assert kernel.task(task['id'])['epoch'] == 1
    assert len(kernel.store.list('messages', task_id=task['id'])) == 1
    kernel.update_task_policy(task['id'], 2, False)
    assert kernel.task(task['id']).get('continuation') is None
    assert len(kernel.store.list('runs', task_id=task['id'])) == 1
    current = kernel.new_message(task['id'], '新的具体要求', 'budget-rejected')
    assert current['epoch'] == 2
    assert kernel.store.list('runs', task_id=task['id'])[-1]['objective'] == '新的具体要求'


def test_stop_or_new_message_cannot_be_overridden_by_old_marker(kernel, repo):
    task, run = create(kernel, repo)
    finish(kernel, run, [{'id': 'more', 'title': '继续研发'}], signal='continue')
    kernel.release_workspace(run['id'])
    kernel.cancel_task(task['id'])
    assert kernel.advance_continuation(task['id']) is None
    assert kernel.task(task['id'])['status'] == 'cancelled'
    assert len(kernel.store.list('runs', task_id=task['id'])) == 1


def test_marker_survives_restart_without_starting_old_unmarked_tasks(kernel, repo):
    task, run = create(kernel, repo)
    finish(kernel, run, [{'id': 'more', 'title': '继续研发'}], signal='continue')
    kernel.release_workspace(run['id'])
    data_dir = kernel.data_dir
    kernel.store.close()
    restored = Kernel(data_dir)
    try:
        restored.recover()
        asyncio.run(Runner(restored).tick())
        queued = restored.store.list('runs', task_id=task['id'])[-1]
        assert queued['state'] == 'queued' and queued['auto_continuation_of'] == run['id']
    finally:
        restored.store.close()


def test_no_checkpoint_or_failed_run_does_not_auto_restart(kernel, repo):
    task, run = create(kernel, repo)
    kernel.set_run_state(run['id'], 'succeeded')
    kernel.publish(run['id'], '普通分析结束。')
    kernel.release_workspace(run['id'])
    assert kernel.advance_continuation(task['id']) is None
    assert len(kernel.store.list('runs', task_id=task['id'])) == 1


def test_native_protocol_fixture_runs_two_stages_in_one_user_turn(kernel, repo, monkeypatch):
    """Real subprocess and RPC, with a deterministic fake CLI instead of inference."""
    import os
    import sys

    from plypath.adapters.native import NativeAdapter

    async def probe(self, profile):
        return {'availability': 'available', 'version': 'fixture', 'resume': 'advertised',
                'read_only': 'native_sandbox', 'account_mode': 'subscription'}

    async def account_status(profile, limits=False):
        return {'authenticated': 'yes', 'identity': 'fixture-user', 'source': 'fixture'}

    def command(self, profile, request):
        # Do not invoke native Codex or any network: talk only to this Runner's local socket.
        script = '''
import json, os, socket, sys, time
prompt = sys.stdin.read()
time.sleep(.2)
def rpc(method, args):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(os.environ["PLYPATH_RPC_SOCKET"])
        client.sendall((json.dumps({"token": os.environ["PLYPATH_RPC_TOKEN"], "method":method, "arguments":args})+"\\n").encode())
        with client.makefile("rb") as stream:
            response = json.loads(stream.readline())
            if "error" in response: raise RuntimeError(str(response))
            return response
status = rpc("status", {})
auto = "继续完成用户已授权的未完事项" in prompt
rpc("checkpoint", {"expected_revision":status["goal_state"]["revision"],
  "pending_work":[{"id":"implement", "title":"实现并验证", "state":"resolved" if auto else "open"}],
  "continuation":"finished" if auto else "continue"})
print(json.dumps({"type":"thread.started", "thread_id":"fixture-native-session"}), flush=True)
print(json.dumps({"type":"item.completed", "item":{"id":"reply", "type":"agent_message", "text":"已完成" if auto else "阶段完成"}}), flush=True)
print(json.dumps({"type":"turn.completed", "usage":{"input_tokens":12,"output_tokens":3}}), flush=True)
'''
        return [sys.executable, '-c', script], {**os.environ, **request['bridge_env']}

    monkeypatch.setattr(NativeAdapter, 'probe', probe)
    monkeypatch.setattr(NativeAdapter, 'command', command)
    monkeypatch.setattr('plypath.adapters.accounts.account_status', account_status)
    project = kernel.register_project(str(repo))
    task = kernel.create_task(project['id'], '按要求完成研发及验证', 'codex-local', max_runs=3,
                              execution_options={'model':'gpt-6.1-terra','owner_speed':'fast',
                                                 'priority':'fastest_reliable'})

    async def scenario():
        runner = Runner(kernel)
        await runner.start()
        try:
            for _ in range(180):
                runs = kernel.store.list('runs', task_id=task['id'])
                if len(runs) == 2 and runs[1]['state'] in {'succeeded', 'failed'} and not runner.background:
                    break
                await asyncio.sleep(.05)
            assert len(runs) == 2, runs
            assert [run['state'] for run in runs] == ['succeeded', 'succeeded'], runs
            assert runs[1]['auto_continuation_of'] == runs[0]['id']
            assert runs[1]['epoch'] == 1 and runs[1]['speed_mode'] == 'fast'
            assert memory(kernel, task['id'])['pending_work'][0]['state'] == 'resolved'
            assert len(kernel.store.list('deliverables', task_id=task['id'])) == 2
            assert len(kernel.store.list('messages', task_id=task['id'])) == 1
        finally:
            await runner.stop()

    asyncio.run(scenario())


def test_blocked_part_does_not_prevent_independent_open_work(kernel, repo):
    task, run = create(kernel, repo)
    finish(kernel, run, [{'id':'vpn', 'title':'恢复连接', 'state':'blocked'},
                         {'id':'implementation', 'title':'完成独立实现', 'state':'open'}])
    kernel.release_workspace(run['id'])
    assert kernel.advance_continuation(task['id'])['state'] == 'queued'


def test_fully_blocked_work_does_not_spend_more_budget(kernel, repo):
    task, run = create(kernel, repo)
    finish(kernel, run, [{'id':'vpn', 'title':'恢复连接', 'state':'blocked'}])
    kernel.release_workspace(run['id'])
    assert kernel.advance_continuation(task['id']) is None
    assert kernel.task(task['id'])['continuation']['state'] == 'waiting_user'
    assert len(kernel.store.list('runs', task_id=task['id'])) == 1


def test_changed_native_identity_is_not_switched_automatically(kernel, repo):
    task, run = create(kernel, repo)
    finish(kernel, run, [{'id':'implementation', 'title':'完成实现'}], signal='continue')
    kernel.release_workspace(run['id'])
    with kernel.store.transaction():
        profile = kernel.store.get('agent_profiles', 'codex-local')
        kernel.store.patch('account_connections', profile['connection_id'], generation=99)
    assert kernel.advance_continuation(task['id']) is None
    assert kernel.task(task['id'])['continuation']['state'] == 'waiting_user'
    assert len(kernel.store.list('runs', task_id=task['id'])) == 1


def test_new_instruction_supersedes_pending_automatic_continuation(kernel, repo):
    task, run = create(kernel, repo)
    finish(kernel, run, [{'id':'more', 'title':'继续研发'}], signal='continue')
    kernel.release_workspace(run['id'])
    kernel.new_message(task['id'], '改变需求并继续', 'replacement')
    assert kernel.advance_continuation(task['id']) is None
    runs = kernel.store.list('runs', task_id=task['id'])
    assert len(runs) == 2 and runs[-1]['epoch'] == 2
    assert runs[-1]['objective'] == '改变需求并继续'
