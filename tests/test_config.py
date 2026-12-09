from handover.config import Settings


def test_cloud_target_derived():
    cloud = Settings.from_env({"MEKO_URL": "https://mcp.mekodata.ai/mcp"})
    assert cloud.meko_target == "cloud"
    local = Settings.from_env({"MEKO_URL": "http://127.0.0.1:7777/mcp"})
    assert local.meko_target == "local"


def test_defaults_from_explicit_env():
    s = Settings.from_env({})
    assert s.meko_url == "http://127.0.0.1:7777/mcp"
    assert s.meko_token is None and s.model_backend == "local"
    assert s.local_model_url == "http://localhost:1234/v1"
    assert s.claude_effort == "medium"
