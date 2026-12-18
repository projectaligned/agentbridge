"""Local review and a simulated Discord transport. No accounts, secrets or messages."""

import json
from email.message import EmailMessage
from urllib.parse import parse_qs, urlsplit

import pytest

import agentbridge as app

BOT = "123456789012345678"
MID = "200000000000000001"
TARGET = app.destination("https://discord.com/channels/100000000000000001/100000000000000002")
ROUTE = app.Route(TARGET, BOT, "example")
TOKEN = "example-only-" * 4


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake(token, path, payload=None):
        assert token == TOKEN
        seen.append((path, payload))
        if path == "/users/@me":
            return {"id": BOT, "bot": True}
        if path == f"/channels/{TARGET.channel}":
            return {"id": TARGET.channel, "name": "example", "guild_id": TARGET.guild, "type": 0}
        assert path == TARGET.messages
        return {"channel_id": TARGET.channel, "author": {"id": BOT}, "id": MID}

    monkeypatch.setattr(app, "request", fake)
    return seen


def test_public_install_link():
    url = urlsplit(app.invite(BOT, TARGET))
    assert url.netloc == "discord.com" and url.path == "/oauth2/authorize"
    assert parse_qs(url.query) == {"client_id": [BOT], "scope": ["bot"], "permissions": ["3072"],
                                   "guild_id": [TARGET.guild], "disable_guild_select": ["true"]}
    with pytest.raises(ValueError):
        app.invite(BOT + "&permissions=8", TARGET)


def test_review_edit_and_post_only_final_once(calls):
    first = app.Publication("unapproved secret", app.identity(TOKEN, TARGET))
    with pytest.raises(ValueError, match="closed"):
        first.submit(TOKEN, approved=False)
    with pytest.raises(ValueError, match="closed"):
        first.submit(TOKEN, approved=True)
    final = app.Publication("final version\r\n@everyone", app.identity(TOKEN, TARGET))
    assert not any(body for _, body in calls)
    with pytest.raises(AttributeError):
        final.text = "silently changed"
    assert final.submit(TOKEN, approved=True) == TARGET.link + "/" + MID
    with pytest.raises(ValueError, match="closed"):
        final.submit(TOKEN, approved=True)
    assert "unapproved secret" not in str(calls)
    [(path, payload)] = [(p, b) for p, b in calls if b]
    assert path == TARGET.messages and payload["content"] == "final version\n@everyone"
    assert payload["allowed_mentions"] == {"parse": [], "replied_user": False}
    assert payload["flags"] == 4 and payload["enforce_nonce"]


@pytest.mark.parametrize("field,value", [("id", "wrong"), ("guild_id", "wrong"), ("type", 1)])
def test_wrong_destination_fails_closed(monkeypatch, field, value):
    def fake(token, path, payload=None):
        assert payload is None
        if path == "/users/@me":
            return {"id": BOT, "bot": True}
        return {"id": TARGET.channel, "name": "example", "guild_id": TARGET.guild, "type": 0, field: value}
    monkeypatch.setattr(app, "request", fake)
    with pytest.raises(ValueError, match="original"):
        app.identity(TOKEN, TARGET)


def test_non_bot_account_rejected(monkeypatch):
    monkeypatch.setattr(app, "request", lambda *args: {"id": BOT, "bot": False})
    with pytest.raises(ValueError, match="bot account"):
        app.identity(TOKEN, TARGET)


@pytest.mark.parametrize("text", [" ", "😀" * 1001, "remove\n> history", "hide\u202e", "terminal\x1b[2J",
                                   "https://discord.com/api/webhooks/123/token", "tabs\there"])
def test_block_unsafe_message(text):
    with pytest.raises(ValueError):
        app.checked(text)


def test_no_token_in_post(calls):
    with pytest.raises(ValueError, match="credential"):
        app.Publication(TOKEN, ROUTE).submit(TOKEN, approved=True)
    assert not calls


@pytest.mark.parametrize("lost", [True, False])
def test_lost_or_wrong_ack_is_terminal(monkeypatch, lost):
    seen = []

    def fake(token, path, payload):
        seen.append(path)
        if lost:
            raise TimeoutError(TOKEN)
        return {"channel_id": "wrong", "id": MID, "author": {"id": BOT}}

    monkeypatch.setattr(app, "request", fake)
    post = app.Publication("final", ROUTE)
    with pytest.raises(RuntimeError, match="uncertain") as err:
        post.submit(TOKEN, approved=True)
    assert TOKEN not in str(err.value)
    with pytest.raises(ValueError, match="closed"):
        post.submit(TOKEN, approved=True)
    assert seen == [TARGET.messages]


def test_plain_text_only_import(tmp_path, calls):
    mail = EmailMessage()
    mail["Subject"] = "Private metadata"
    mail["From"] = "private@example.org"
    mail.set_content("A suggestion.")
    mail.add_alternative("<p>hidden HTML</p>", subtype="html")
    path = tmp_path / "draft.eml"
    path.write_bytes(mail.as_bytes())
    assert app.checked(app.plain_text(path)) == "A suggestion."
    mail.add_attachment(b"private", maintype="application", subtype="octet-stream", filename="hidden.txt")
    path.write_bytes(mail.as_bytes())
    with pytest.raises(ValueError, match="attachments"):
        app.plain_text(path)
    assert not calls


def test_transport_is_pinned_and_never_follows_redirect(monkeypatch):
    requests = []

    class Connection:
        status = 302

        def __init__(self, host, timeout):
            assert host == "discord.com" and timeout > 0

        def request(self, method, path, body, headers):
            assert headers["Authorization"] == "Bot " + TOKEN
            assert json.loads(body)["content"] == "approved"
            requests.append((method, path))

        def getresponse(self):
            return self

        def close(self):
            pass

    monkeypatch.setattr(app, "HTTPSConnection", Connection)
    with pytest.raises(ValueError, match="Only"):
        app.request(TOKEN, "/channels/333/messages", {"content": "unapproved"})
    with pytest.raises(RuntimeError, match="uncertain"):
        app.Publication("approved", ROUTE).submit(TOKEN, approved=True)
    assert requests == [("POST", "/api/v10" + TARGET.messages)]


@pytest.mark.parametrize("allow", [False, True])
def test_terminal_requires_specific_human_input(calls, monkeypatch, tmp_path, allow, capsys):
    path = tmp_path / "draft.txt"
    path.write_text("approved text")
    monkeypatch.setattr(app.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(app.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(app.getpass, "getpass", lambda prompt: TOKEN)
    monkeypatch.setattr("builtins.input", lambda prompt: prompt.split(" to publish")[0][5:] if allow else "yes")
    app.terminal(path, TARGET.link)
    out = capsys.readouterr().out
    assert "approved text" in out and TOKEN not in out
    assert sum(bool(b) for _, b in calls) == int(allow)


@pytest.mark.parametrize("link", [
    "https://example.com/channels/100000000000000001/100000000000000002",
    "https://discord.com/channels/@me/100000000000000002",
    TARGET.link + "/100000000000000003", TARGET.link + "?token=fake", TARGET.link + "/../anything",
    "http://discord.com/channels/100000000000000001/100000000000000002",
])
def test_reject_non_channel_urls(link):
    with pytest.raises(ValueError, match="Channel Link"):
        app.destination(link)
