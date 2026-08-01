import pytest

from kusama import mcp_server


def test_api_request_uses_user_bearer_token(monkeypatch):
    captured = {}

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"datasets": []}

    def request(method, url, **kwargs):
        captured.update(method=method, url=url, **kwargs)
        return Response()

    monkeypatch.setenv("KUSAMA_MCP_ACCESS_TOKEN", "user-access-token")
    monkeypatch.setenv("KUSAMA_API_BASE_URL", "https://api.kusama.test/")
    monkeypatch.setattr(mcp_server.httpx, "request", request)

    assert mcp_server._api_request("GET", "/project-context") == {"datasets": []}
    assert captured == {
        "method": "GET",
        "url": "https://api.kusama.test/project-context",
        "headers": {"Authorization": "Bearer user-access-token"},
        "json": None,
        "timeout": 30,
    }


def test_api_request_requires_user_token(monkeypatch):
    monkeypatch.delenv("KUSAMA_MCP_ACCESS_TOKEN", raising=False)

    with pytest.raises(RuntimeError, match="KUSAMA_MCP_ACCESS_TOKEN"):
        mcp_server._api_request("GET", "/project-context")
