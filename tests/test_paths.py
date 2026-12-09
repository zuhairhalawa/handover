"""Project-root anchoring and the lifetime budget file guard. Synthetic data, no network."""
from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from handover import paths
from handover.config import Settings


def test_files_are_anchored_to_the_project_root_not_the_current_folder(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    (root / "sub" / "deeper").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nname = "handover"\n')
    monkeypatch.delenv("HANDOVER_ROOT")
    monkeypatch.setattr(paths, "__file__", str(tmp_path / "elsewhere" / "paths.py"))  # not an editable install
    monkeypatch.chdir(root / "sub" / "deeper")
    assert paths.project_root() == root.resolve()
    assert paths.usage_file() == root.resolve() / ".meko_usage.json"
    assert paths.runs_dir() == root.resolve() / "runs" and paths.research_dir() == root.resolve() / "research"
    s = Settings.from_env({"MEKO_URL": "http://127.0.0.1:7777/mcp"})
    assert s.runs_dir == root.resolve() / "runs"


def test_the_package_location_wins_over_another_project_in_the_current_folder(tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    (other / "pyproject.toml").write_text('[project]\nname = "something-else"\n')
    monkeypatch.delenv("HANDOVER_ROOT")
    monkeypatch.chdir(other)
    root = paths.project_root()
    assert (root / "pyproject.toml").exists() and root != other.resolve()
    assert (root / "src" / "handover" / "paths.py").exists()


def test_ops_and_postgres_defaults_live_under_the_root_runs(tmp_path):
    from handover.meddb.postgres import PostgresMedDB
    from handover.meko.client import MekoClient
    from handover.meko.ops import MekoOps
    ops = MekoOps(MekoClient("http://fake/mcp", None))
    assert ops.registry_path == tmp_path / "runs" / ".kb_registry.json"
    assert ops.amp_state_path == tmp_path / "runs" / ".amp_admin.json"
    assert PostgresMedDB("host=x")._roles_path == tmp_path / "runs" / ".amp_roles.json"


# -- the budget file guard ------------------------------------------------------------------------

def _cloud_env(monkeypatch, tmp_path):
    for k, v in {"MEKO_URL": "https://mcp.mekodata.ai/mcp", "MEKO_TOKEN": "fake-token-for-test",
                 "MEKO_BILLING_TOKEN": "", "MODEL_BACKEND": "local", "LOCAL_MODEL_URL": "",
                 "LOCAL_MODEL_NAME": "", "ANTHROPIC_API_KEY": ""}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(tmp_path)


def _used_account():
    from handover.meko.fake import FakeMeko
    fake = FakeMeko()
    fake.datapacks["showcase-clinical"] = "dp-old"
    return fake


@pytest.mark.parametrize("args", [["seed", "--prefix", "showcase"], ["run", "--arm", "shared", "--patients", "1",
                                                                       "--run-id", "r", "--cloud"], ["probe"]])
def test_cloud_command_refuses_when_the_usage_file_is_missing_on_a_used_account(tmp_path, monkeypatch, args):
    import handover.cli as cli
    _cloud_env(monkeypatch, tmp_path)
    fake = _used_account()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    res = CliRunner().invoke(cli.app, args)
    assert res.exit_code != 0
    assert "lifetime budget file is missing" in res.output and "--i-know-budget-reset" in res.output
    assert not (tmp_path / ".meko_usage.json").exists()  # still missing: the next run refuses too
    assert [c for c, _ in fake.calls if c not in ("conversation_create", "datapack_list")] == []


def test_the_reset_flag_lets_it_run_and_a_new_account_needs_no_flag(tmp_path, monkeypatch):
    import handover.cli as cli
    from handover.meko.fake import FakeMeko
    _cloud_env(monkeypatch, tmp_path)
    fake = _used_account()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    res = CliRunner().invoke(cli.app, ["seed", "--prefix", "showcase", "--i-know-budget-reset"])
    assert res.exit_code == 0, res.output
    assert (tmp_path / ".meko_usage.json").exists()
    (tmp_path / ".meko_usage.json").unlink()
    fresh = FakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fresh.transport)
    res = CliRunner().invoke(cli.app, ["seed", "--prefix", "showcase"])
    assert res.exit_code == 0, res.output
    assert Path(tmp_path / ".meko_usage.json").exists()


def test_local_commands_never_check(tmp_path, monkeypatch):
    import handover.cli as cli
    monkeypatch.setenv("MEKO_URL", "http://127.0.0.1:7777/mcp")
    monkeypatch.setenv("MEKO_TOKEN", "")
    monkeypatch.setenv("MEKO_BILLING_TOKEN", "")
    fake = _used_account()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    res = CliRunner().invoke(cli.app, ["seed", "--prefix", "showcase"])
    assert res.exit_code == 0, res.output
    assert not (tmp_path / ".meko_usage.json").exists()
