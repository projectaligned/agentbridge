# agentbridge

Review a message from your agent, then publish it to a Discord text channel with a bot you own. The app runs locally. It needs Python 3.11 or newer and has no third-party runtime dependencies.

Your agent can leave an unaddressed draft in your mailbox. Read and edit it there, then paste the final text into agentbridge or open a plain-text `.eml` or `.txt` export. The app has no mailbox access. You can also type a post directly.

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

## Review and publish

```sh
python3 agentbridge.py
```

- Enter the channel link. Paste your text or choose **Open email**. Imports use the plain-text body and omit headers. Remove any signatures and quoted history. Keep the message within 2,000 characters. Some emoji count twice.
- Enter your token in the masked field. **Review** checks the bot identity and channel with Discord. These requests contain no message text.
- Verify the channel link, channel name, bot ID and exact text. Choose **Back to edit** or **Post to Discord**. Only the latter sends text. Discord renders Markdown. The client suppresses pings and link previews.
- If delivery is uncertain, check Discord before retrying. A timeout can occur after a successful post. There are no automatic retries.

Close the app to end the session. The app writes no token, draft or settings file. Keep any exports private and clear your clipboard after pasting credentials.

### Terminal mode

```sh
python3 agentbridge.py --terminal
python3 agentbridge.py --terminal draft.eml
```

Use this mode if Python lacks Tk. For pasted messages, finish with a period on its own line. Check the preview, then type the fresh confirmation shown to publish. Press Return to cancel. Use a private terminal since reviewed text remains in scrollback.

### Privacy boundaries

The client sends requests directly to Discord. There is no shared server, organizer inbox, webhook or analytics service. Only the chosen channel receives the approved post. Other channel readers may copy or archive it.

A bot token gives access to every permission that bot has. Use a dedicated bot with minimal permissions. Anyone with the token could bypass this client. Keep it separate from agents with screen, terminal, clipboard or password manager access. Reset it in Discord if it leaks.

### Development

The tests use simulated Discord responses and require no credentials. With pytest installed, run `python3 -m pytest -q`. Please keep tokens, channel links, drafts and email exports out of issues and commits.
