import json

from handover.meko.client import MekoClient
from handover.meko.fake import FakeMeko
from handover.meko.ops import EXPECTED_TOOLS, MekoOps
from handover.probe import run_probe


def add_optional_tools(monkeypatch):
    monkeypatch.setattr(
        FakeMeko, "_tool_amp_core_budget",
        lambda self, **_: {"tier": "free", "next_tier": "standard", "used_cores": 0, "max_cores": 0.5, "at_limit": False},
        raising=False,
    )
    monkeypatch.setattr(
        FakeMeko, "_tool_selflearning_status",
        lambda self, **_: {
            "quality": {"pct": None, "searches": 12, "high": 3},
            "todos": [{"id": "t-add-1", "state": "todo"}, {"id": "t-clarify-2", "state": "todo"}],
        },
        raising=False,
    )


def make(fake=None):
    fake = fake or FakeMeko()
    client = MekoClient("http://fake/mcp", None, transport=fake.transport())
    return fake, MekoOps(client), client


def test_report_lists_tools_and_nothing_missing(tmp_path):
    fake, ops, client = make()
    report = run_probe(ops, client, tmp_path, "local")
    assert set(report.tools) == EXPECTED_TOOLS
    assert report.missing_expected == []


def test_missing_expected_names_removed_tool(tmp_path, monkeypatch):
    monkeypatch.delattr(FakeMeko, "_tool_memory_promote")
    fake, ops, client = make()
    report = run_probe(ops, client, tmp_path, "local")
    assert report.missing_expected == ["memory_promote"]


def test_no_amp_or_selflearning_in_fake(tmp_path):
    fake, ops, client = make()
    report = run_probe(ops, client, tmp_path, "local")
    assert report.has_amp is False and report.amp_usable is None
    assert report.has_selflearning is False and report.selflearning_usable is None
    names = [c for c, _ in fake.calls]
    assert "amp_core_budget" not in names and "selflearning_status" not in names


def test_amp_and_selflearning_usable_when_present(tmp_path, monkeypatch):
    add_optional_tools(monkeypatch)
    fake, ops, client = make()
    report = run_probe(ops, client, tmp_path, "local")
    assert report.has_amp and report.amp_usable is True
    assert report.has_selflearning and report.selflearning_usable is True
    # Both optional tools answer from the real response shapes; the notes summarise them.
    assert any("tier=free" in n and "max_cores=0.5" in n and "at_limit=False" in n for n in report.notes)
    assert any("searches=12" in n and "high=3" in n and "t-add-1" in n and "t-clarify-2" in n for n in report.notes)


def test_datapack_list_is_called_exactly_once(tmp_path):
    fake, ops, client = make()
    run_probe(ops, client, tmp_path, "local")  # creates the probe datapack
    assert [c for c, _ in fake.calls].count("datapack_list") == 1
    fake.calls.clear()
    run_probe(ops, client, tmp_path, "local")  # exists
    assert [c for c, _ in fake.calls].count("datapack_list") == 1


def test_probe_has_no_hardcoded_tool_names():
    import re
    from pathlib import Path

    src = Path(__file__).parents[1].joinpath("src/handover/probe.py").read_text()
    assert not re.search(r"""["'](datapack_|amp_|selflearning_)""", src)


def test_errors_in_optional_tools_do_not_fail_probe(tmp_path, monkeypatch):
    def boom(self, **_):
        from handover.meko.fake import _ToolError
        raise _ToolError("plan does not include this")

    monkeypatch.setattr(FakeMeko, "_tool_amp_core_budget", boom, raising=False)
    monkeypatch.setattr(FakeMeko, "_tool_selflearning_status", boom, raising=False)
    fake, ops, client = make()
    report = run_probe(ops, client, tmp_path, "local")
    assert report.amp_usable is False and report.selflearning_usable is False
    assert any("plan does not include this" in n for n in report.notes)


def test_cloud_target_checks_the_cloud_only_tools(tmp_path):
    from handover.meko.ops import CLOUD_TOOLS

    fake, ops, client = make()
    assert run_probe(ops, client, tmp_path, "cloud").missing_expected == sorted(CLOUD_TOOLS)
    assert run_probe(ops, client, tmp_path, "local").missing_expected == []


def test_files_written(tmp_path):
    fake, ops, client = make()
    run_probe(ops, client, tmp_path, "cloud")
    schemas = json.loads((tmp_path / "meko-tools-cloud.json").read_text())
    assert {t["name"] for t in schemas} == EXPECTED_TOOLS
    md = (tmp_path / "meko-probe-cloud.md").read_text()
    assert "cloud" in md and "memory_add" in md and "Synthetic data. Not for clinical use." in md


def test_no_datapack_create_when_it_exists(tmp_path):
    fake, ops, client = make()
    ops.ensure_datapack("showcase-guidelines")
    fake.calls.clear()
    run_probe(ops, client, tmp_path, "local")
    assert "datapack_create" not in [c for c, _ in fake.calls]


def test_creates_datapack_once_and_lists_existing_names(tmp_path):
    fake, ops, client = make()
    ops.ensure_datapack("meko_default_datapack")
    report = run_probe(ops, client, tmp_path, "local")
    run_probe(ops, client, tmp_path, "local")
    assert [c for c, _ in fake.calls].count("datapack_create") == 2  # default + showcase, once each
    assert any("meko_default_datapack" in n for n in report.notes)


def test_cli_entry_registered():
    from handover.cli import app
    from typer.testing import CliRunner

    res = CliRunner().invoke(app, ["--help"])
    assert res.exit_code == 0 and "probe" in res.output


def test_cli_probe_end_to_end_against_fake_meko(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    from handover.meko.fake import CloudFakeMeko

    add_optional_tools(monkeypatch)
    fake = CloudFakeMeko()  # a cloud target is also checked for the showcase's Cloud-only tools
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEKO_URL", "https://mcp.mekodata.ai/mcp")  # cloud target: exercises the budget wiring
    monkeypatch.setenv("MEKO_TOKEN", "")
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    (tmp_path / ".meko_usage.json").write_text("{}")  # an account already in use (no budget-file check listing)
    res = CliRunner().invoke(cli.app, ["probe"])
    assert res.exit_code == 0, res.output
    assert "missing expected: none" in res.output
    assert "amp: present=True usable=True" in res.output
    assert "tier=free" in res.output
    assert (tmp_path / "research/meko-tools-cloud.json").exists()
    assert (tmp_path / "research/meko-probe-cloud.md").exists()
    assert (tmp_path / "runs/probe-events.jsonl").exists()
    usage = json.loads((tmp_path / ".meko_usage.json").read_text())
    assert usage == {"conversations": 1, "datapacks": 1}  # control conversation + the probe datapack
    assert [c for c, _ in fake.calls].count("datapack_list") == 1
