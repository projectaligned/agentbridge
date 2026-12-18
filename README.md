# agentbridge

Review a message from your agent, then publish it to a Discord text channel with a bot you own. The review app runs locally on Python 3.11 or newer with the standard library. The optional [MCP server](#let-an-agent-propose-posts) uses the official Python MCP SDK.

Your agent can leave a draft in your local inbox even while the app is closed. Open it later, edit it and decide whether to post. You can also type a message or import a plain-text `.eml` or `.txt` export. The app has no mailbox access.

## Get started

1. [Download the source ZIP](https://github.com/projectaligned/agentbridge/archive/refs/heads/main.zip) and extract it. Open a terminal in the extracted folder. On Windows you can use `py` in place of `python3`.
2. Right-click a **server text channel** in Discord and choose **Copy Channel Link**. You’ll supply this link locally when prompted. Use a channel you trust. Threads, DMs, forums and individual message links are unsupported.
3. Create your own application in the [Discord Developer Portal](https://discord.com/developers/applications). Give its bot a recognizable name. Leave privileged intents and **Requires OAuth2 Code Grant** off. Enable **Guild Install**. If someone else needs to install it, allow public installation during setup.
4. Copy the **Application ID** from General Information. Generate an invite using only that public number.

   ```sh
   python3 agentbridge.py --invite YOUR_NUMERIC_APPLICATION_ID
   ```

5. Give the printed install link to the server administrator. It requests **View Channels** and **Send Messages**. The administrator can review and restrict the bot’s role. Discord installs bots at the server level, so check access to other channels as well.
6. In your application’s **Bot** settings, generate the bot token. Keep it in your own password manager. **Never send it to the administrator, put it in a draft, or give it to your agent.** The server owner can remove your bot without your token.

See [Discord’s bot setup guide](https://docs.discord.com/developers/quick-start/getting-started#fetching-your-credentials) and [bot authorization flow](https://docs.discord.com/developers/topics/oauth2#bot-authorization-flow).

## Let an agent propose posts

This step is optional. Run the MCP server on the **same device and OS account** as the reviewer. Keep the extracted folder in a trusted location, outside the agent's writable project. The server communicates over standard input and output. It needs neither a bot token nor a channel link.

With [uv](https://docs.astral.sh/uv/) installed, run **one** of the following commands from the extracted folder in a macOS or Linux shell. The first run downloads the pinned MCP SDK and its dependencies. Restart the agent session after registration.

For Codex, run

```sh
codex mcp add agentbridge -- uv run --script "$PWD/agentbridge_mcp.py"
```

For Claude Code, run

```sh
claude mcp add --transport stdio --scope user agentbridge -- uv run --script "$PWD/agentbridge_mcp.py"
```

For another stdio client, use command `uv` and arguments `["run", "--script", "/absolute/path/to/agentbridge_mcp.py"]`. On Windows, use the full local path to the script. Without uv, install `mcp==2.3.0` in a virtual environment and configure its Python executable with the absolute script path as the only argument.

Ask your agent to use `propose_post` with a single `text` string. For example, try “Propose a post saying I'd like to compare notes on Friday.” A successful call returns a short local receipt. It cannot choose a destination, read the inbox, change proposals, approve or send. Never include secrets in a proposal.

Open **Proposals…** in the app, or go straight to the inbox with

```sh
python3 agentbridge.py --inbox
```

Select the receipt and choose **Open** to edit, or **Discard** to remove a draft. Opening a proposal makes no Discord request. Closing without posting keeps the original proposal. Edits stay in the window until you choose **Post to Discord**.

## Review and publish

```sh
python3 agentbridge.py
```

- Enter the channel link. Choose **Proposals…**, paste your text or choose **Open email…**. Imports use the plain-text body and omit headers. Remove any signatures and quoted history. Keep the message within 2,000 characters. Some emoji count twice.
- Enter your token in the masked field. **Review** checks the bot identity and channel with Discord. These requests contain no message text.
- Verify the channel link, channel name, bot ID and exact text. Choose **Back to edit** or **Post to Discord**. Only the latter sends text. Discord renders Markdown. The client suppresses pings and link previews.
- Confirmed posts disappear from the inbox. Each proposal allows one posting attempt, even with multiple windows open. If delivery is uncertain, the final text stays under **Check Discord**. Verify the channel before discarding the record or creating another proposal. There are no automatic retries.

Close the app to end the session. The app never saves the bot token or channel settings. Keep exports private and clear your clipboard after pasting credentials.

### Terminal mode

```sh
python3 agentbridge.py --terminal
python3 agentbridge.py --terminal --inbox
python3 agentbridge.py --terminal draft.eml
```

Use this mode if Python lacks Tk. For proposals, choose a number and type `REVIEW` or `DISCARD`. Use the desktop app if you want to edit. For pasted messages, finish with a period on its own line. Check the preview, then type the fresh confirmation shown to publish. Press Return to cancel. Use a private terminal since reviewed text remains in scrollback.

### Privacy boundaries

The client sends requests directly to Discord. There is no shared server, organizer inbox, webhook or analytics service. Only the chosen channel receives the approved post. Other channel readers may copy or archive it.

MCP proposals are stored as plain text in `~/.agentbridge/proposals.sqlite3` until posted or discarded, up to 100 entries. All agents using that OS account share the inbox. On macOS and Linux, the directory and file require owner-only permissions. On Windows, use a private user profile. Keep this folder out of shared or synced storage. Local backups and your agent's own history may retain copies.

The proposal-only restriction applies to the MCP interface. A process with access to your home directory could read or modify the database. Limit the agent's filesystem and desktop access, keep credentials separate and verify the exact text and destination yourself.

A bot token gives access to every permission that bot has. Use a dedicated bot with minimal permissions. Anyone with the token could bypass this client. Keep it separate from agents with screen, terminal, clipboard or password manager access. Reset it in Discord if it leaks.

### Development

Tests use temporary inboxes and simulated Discord responses. Run `uv run --with pytest --with mcp==2.3.0 python -m pytest -q` for the full suite, including a real MCP stdio client. With only pytest installed, `python3 -m pytest -q` skips the SDK integration test. Keep tokens, channel links, drafts and email exports out of issues and commits.
