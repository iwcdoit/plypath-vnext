"""Lead-side checks for knowledge version/verification binding.

These tests deliberately live outside tests/test_kernel.py so the delegated
confirm_knowledge change can be adopted without touching its test surface.
"""

from pathlib import Path

import pytest

from plypath.domain import DomainError
from plypath.workspace import git


def _head(repo) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def _evidence_count(kernel, task) -> int:
    return len(kernel.store.list("evidence", task_id=task["id"]))


def test_add_knowledge_binds_version_to_project_head(kernel, task, repo):
    item = kernel.add_knowledge(task["project_id"], "当前源码里的一个事实", task["id"], [])

    assert item["version"] == task["base_commit"] == _head(repo)
    assert item["source_task_id"] == task["id"]
    assert item["trust_state"] == "observed"

    verified = kernel.confirm_knowledge(item["id"])
    assert verified["trust_state"] == "verified"
    evidence = kernel.store.get("evidence", verified["evidence_ids"][-1])
    assert evidence["kind"] == "fact_confirmation"
    assert evidence["source"] == "user_confirmation"
    assert evidence["project_commit"] == item["version"]
    assert evidence["content"] == item["content"]


def test_version_advance_invalidates_confirm_without_new_evidence(kernel, task, repo):
    item = kernel.add_knowledge(task["project_id"], "只对基线版本成立的事实", task["id"], [])
    before = _evidence_count(kernel, task)

    (Path(repo) / "new.txt").write_text("new revision")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "change version")

    stale = next(k for k in kernel.knowledge(task["project_id"]) if k["id"] == item["id"])
    assert stale["trust_state"] == "stale"

    with pytest.raises(DomainError) as caught:
        kernel.confirm_knowledge(item["id"])

    assert caught.value.code == "stale_knowledge"
    assert _evidence_count(kernel, task) == before
    persisted = kernel.store.get("project_knowledge", item["id"])
    assert persisted["trust_state"] == "stale"
    assert persisted["evidence_ids"] == item["evidence_ids"]


def test_retracted_knowledge_rejected_without_new_evidence(kernel, task):
    item = kernel.add_knowledge(task["project_id"], "随后被撤销的事实", task["id"], [])
    assert kernel.retract_knowledge(item["id"])["trust_state"] == "retracted"
    before = _evidence_count(kernel, task)

    with pytest.raises(DomainError) as caught:
        kernel.confirm_knowledge(item["id"])

    assert caught.value.code == "knowledge_retracted"
    assert _evidence_count(kernel, task) == before
    persisted = kernel.store.get("project_knowledge", item["id"])
    assert persisted["trust_state"] == "retracted"
    assert persisted["evidence_ids"] == item["evidence_ids"]
