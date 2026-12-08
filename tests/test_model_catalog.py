import asyncio
import json

from plypath.adapters.catalog import model_catalog


def test_catalog_uses_only_metadata_rpcs_and_does_not_start_inference(monkeypatch):
    async def scenario():
        methods = []

        class Process:
            pid = 12345
            returncode = None

            def __init__(self):
                self.stdout = asyncio.StreamReader()
                self.stderr = asyncio.StreamReader()
                self.stderr.feed_eof()
                self.stdin = self

            def write(self, raw):
                request = json.loads(raw)
                methods.append(request["method"])
                if "id" not in request:
                    return
                result = {} if request["method"] == "initialize" else {"data": [{
                    "model": "catalog-model", "displayName": "Catalog model", "hidden": False,
                    "supportedReasoningEfforts": [{"reasoningEffort": "high"}],
                }], "nextCursor": None}
                self.stdout.feed_data((json.dumps({"id": request["id"], "result": result}) + "\n").encode())

            async def drain(self):
                pass

            async def wait(self):
                self.returncode = 0
                return 0

        process = Process()

        async def spawn(*args, **kwargs):
            assert args == ("codex-fixture", "app-server", "--listen", "stdio://")
            return process

        monkeypatch.setattr("plypath.adapters.catalog.asyncio.create_subprocess_exec", spawn)
        monkeypatch.setattr("plypath.adapters.catalog.os.killpg", lambda *args: None)
        result = await model_catalog({"adapter": "codex_cli", "executable": "codex-fixture"})
        assert methods == ["initialize", "initialized", "model/list"]
        assert result["models"][0]["reasoning_efforts"] == ["high"]
        assert result["access_verified"] is False
        assert result["source"] == "native_app_server_model_list"
        assert process.returncode == 0

    asyncio.run(scenario())


def test_unverified_catalog_does_not_invent_models_or_start_a_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    result = asyncio.run(model_catalog({"adapter": "deepseek_harness", "executable": "never-started"}))
    assert result["models"] == [] and result["source"] == "unknown"
    assert result["access_verified"] is False


def test_deepseek_catalog_reports_only_the_selected_native_model(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    desktop = tmp_path / "profiles/desktop/cordis.patch.yml"
    desktop.parent.mkdir(parents=True)
    desktop.write_text("- id: agent-default-model\n  config:\n    provider: deepseek-account\n    model: flash-fixture\n")
    result = asyncio.run(model_catalog({"adapter": "deepseek_harness", "executable": "never-started"}))
    assert [model["id"] for model in result["models"]] == ["flash-fixture"]
    assert result["source"] == "native_desktop_selection" and not result["access_verified"]
