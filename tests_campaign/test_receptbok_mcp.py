"""MCP-verktyget analyze_reference. Låtsas-appen via httpx.MockTransport: inga anrop till :8000."""

from __future__ import annotations

import json

from .test_mcp_server import _call, _tools, app  # noqa: F401  (app är en fixture)


def test_analyze_reference_posts_to_the_app(app):  # noqa: F811
    result = _call(
        "analyze_reference", {"urls": ["https://www.tiktok.com/@a/video/1"], "profile": "tjr"}
    )
    assert not result.is_error, result.content
    request = app.requests[0]
    assert request.method == "POST" and request.url.path == "/campaign/receptbok"
    assert json.loads(request.content) == {
        "urls": ["https://www.tiktok.com/@a/video/1"],
        "profile": "tjr",
    }


def test_analyze_reference_costs_money_and_asks_first():
    tool = _tools()["analyze_reference"]
    assert tool.description.startswith(
        "Costs money (download, transcription and Claude). Ask Robin first."
    )
    assert tool.annotations.open_world_hint and not tool.annotations.destructive_hint
    assert not tool.annotations.read_only_hint
