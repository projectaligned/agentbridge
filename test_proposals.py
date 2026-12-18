"""No live Discord, user inbox, or credentials are used."""

import asyncio
import os
import sqlite3
import stat
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import agentbridge as app
import proposals
from test_agentbridge import ROUTE, TARGET, TOKEN


@pytest.fixture(autouse=True)
def local_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert Path.home() == tmp_path

    def offline(*args, **kwargs):
        pytest.fail("Unexpected Discord request")

    monkeypatch.setattr(app, "request", offline)
    return tmp_path / ".agentbridge"


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setattr(app.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(app.sys.stdout, "isatty", lambda: True)

    def run(*answers):
        replies = iter(answers)
        monkeypatch.setattr("builtins.input", lambda _: next(replies))
        app.terminal(None, TARGET.link, inbox=True)

    return run


def test_private_storage_and_bounded_queue(local_home, monkeypatch):
    monkeypatch.setattr(proposals, "CAPACITY", 2)
    key = proposals.propose(" first\r\nline ")
    proposals.propose("second")
    with pytest.raises(ValueError, match="full"):
        proposals.propose("third")
    first, second = proposals.inbox()
    assert first.id == key and key[:8] in first.label and not first.attempted
    assert first.text == "first\nline" and second.text == "second"
    if os.name == "posix":
        assert stat.S_IMODE(local_home.stat().st_mode) == 0o700
        assert stat.S_IMODE((local_home / "proposals.sqlite3").stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes and symlink tests")
@pytest.mark.parametrize("target", ["inbox", "database"])
def test_no_shared_or_redirected_inbox(local_home, target):
    if target == "database":
        local_home.mkdir(mode=0o700)
        path = local_home / "proposals.sqlite3"
        path.touch(mode=0o600)
    else:
        path = local_home
        path.mkdir(mode=0o700)
    path.chmod(0o755)
    with pytest.raises(ValueError, match="owner"):
        proposals.propose("private")
    moved = path.rename(path.with_suffix(".real"))
    path.symlink_to(moved)
    with pytest.raises(ValueError, match="links"):
        proposals.propose("private")


def test_cancel_or_discard_without_connection(terminal):
    terminal()
    proposals.propose("my draft")
    terminal("")
    terminal("1", "")
    [draft] = proposals.inbox()
    terminal("1", "DISCARD")
    assert proposals.inbox() == []
    with pytest.raises(ValueError, match="removed"):
        app.Publication(draft.text, ROUTE, draft).submit(TOKEN, approved=True)


def test_terminal_requires_confirmation_and_preserves_pending_on_cancel(terminal, monkeypatch):
    proposals.propose("ready to review")
    monkeypatch.setattr(app.getpass, "getpass", lambda _: TOKEN)
    monkeypatch.setattr(app, "identity", lambda *_: ROUTE)
    terminal("1", "REVIEW", "yes")
    [pending] = proposals.inbox()
    assert not pending.attempted
    sent = []

    def send(token, path, payload):
        sent.append((path, payload["content"]))
        return {"id": "200000000000000001", "author": {"id": ROUTE.bot}, "channel_id": TARGET.channel}

    monkeypatch.setattr(app, "request", send)
    monkeypatch.setattr(app.secrets, "token_hex", lambda count: "cafe12")
    terminal("1", "REVIEW", "POST cafe12")
    assert sent == [(TARGET.messages, "ready to review")]
    assert proposals.inbox() == []


def test_approval_claims_once_across_windows_and_keeps_uncertain_text(monkeypatch, terminal):
    proposals.propose("original")
    [draft] = proposals.inbox()
    seen = []

    def timeout(token, path, payload):
        seen.append(payload["content"])
        raise TimeoutError

    def publish(text):
        with pytest.raises((RuntimeError, ValueError)) as exc:
            app.Publication(text, ROUTE, draft).submit(TOKEN, approved=True)
        return str(exc.value)

    monkeypatch.setattr(app, "request", timeout)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, ("edited A", "edited B")))
    assert len(seen) == 1
    assert any("uncertain" in s for s in results) and any("already attempted" in s for s in results)
    proposals.remove(draft)  # Stale discard must not clear the attempt.
    [attempt] = proposals.inbox()
    assert attempt.attempted and attempt.text == seen[0]
    terminal("1", "REVIEW")
    assert len(seen) == 1
    terminal("1", "DISCARD")
    assert not proposals.inbox()


def test_no_text_or_token_written_on_canceled_review():
    proposals.propose("original")
    [draft] = proposals.inbox()
    with pytest.raises(ValueError, match="closed"):
        app.Publication("edited", ROUTE, draft).submit(TOKEN, approved=False)
    with pytest.raises(ValueError, match="credential"):
        app.Publication(TOKEN, ROUTE, draft).submit(TOKEN, approved=True)
    assert proposals.inbox() == [draft]


def test_acknowledged_post_survives_cleanup_failure(monkeypatch):
    proposals.propose("original")
    [draft] = proposals.inbox()
    post = app.Publication("approved", ROUTE, draft)

    def fail(_):
        raise sqlite3.OperationalError("busy")

    def send(token, path, payload):
        assert payload["content"] == "approved"
        return {"id": "200000000000000001", "author": {"id": ROUTE.bot}, "channel_id": TARGET.channel}

    monkeypatch.setattr(proposals, "remove", fail)
    monkeypatch.setattr(app, "request", send)
    assert post.submit(TOKEN, approved=True).startswith(TARGET.link)
    assert post.cleanup_needed and proposals.inbox()[0].attempted


def test_mcp_stdio_only_proposes_and_survives_server_exit(tmp_path):
    mcp = pytest.importorskip("mcp")
    if not hasattr(mcp, "Client"):
        pytest.skip("Requires the optional mcp 2.3.0 SDK")

    async def run():
        server = mcp.StdioServerParameters(
            command=sys.executable, args=[str(Path(__file__).with_name("agentbridge_mcp.py"))],
            env={"HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}, cwd=tmp_path,
        )
        async with mcp.Client(server, read_timeout_seconds=10) as client:
            [tool] = (await client.list_tools()).tools
            assert tool.name == "propose_post"
            assert tool.input_schema["additionalProperties"] is False
            assert list(tool.input_schema["properties"]) == ["text"]
            for name in ("send", "approve", "list", "delete", "edit", "status", "publish", "read"):
                result = await client.call_tool(name, {"text": "test"})
                assert result.is_error
            for bad in ({}, {"text": 1}, {"text": " "}, {"text": "x" * 2001}, {"text": "hide\u202e"},
                        {"text": "https://discord.com/api/webhooks/123/token"},
                        *({"text": "no", key: "private-data"} for key in
                          ("token", "channel", "id", "approved", "path", "webhook", "send"))):
                result = await client.call_tool("propose_post", bad)
                assert result.is_error and "private-data" not in str(result)
            assert proposals.inbox() == []
            result = await client.call_tool("propose_post", {"text": "Keep this draft private. 🐢"})
            assert not result.is_error and "Nothing sent" in str(result)
            assert "Keep this draft" not in str(result) and str(tmp_path) not in str(result)
            return str(result)

    receipt = asyncio.run(run())
    [draft] = proposals.inbox()
    assert draft.id[:8] in receipt and draft.text == "Keep this draft private. 🐢"
    assert not draft.attempted
