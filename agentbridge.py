"""agentbridge · Review locally and publish to a Discord text channel. Python 3.11+, standard library only."""

import argparse
import getpass
import json
import re
import secrets
import sqlite3
import sys
import warnings
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email import policy
from email.parser import BytesParser
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from typing import Any, NamedTuple, TypeVar

import proposals
from proposals import Draft, checked

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
except ImportError:
    tk = None

UNKNOWN = "Delivery uncertain. Check the channel before trying again. No automatic retry."
ATTEMPTED = "Already attempted. Check Discord before discarding. This draft cannot be sent again."
T = TypeVar("T")


class Target(NamedTuple):
    guild: str
    channel: str

    @property
    def link(self) -> str:
        return f"https://discord.com/channels/{self.guild}/{self.channel}"

    @property
    def messages(self) -> str:
        return f"/channels/{self.channel}/messages"


class Route(NamedTuple):
    target: Target
    bot: str
    name: str


def destination(link: str) -> Target:
    match = re.fullmatch(r"https://discord\.com/channels/([1-9][0-9]{16,19})/([1-9][0-9]{16,19})/?", link.strip())
    if not match:
        raise ValueError("Use Copy Channel Link on a Discord server text channel.")
    return Target(match[1], match[2])


def invite(app_id: str, target: Target) -> str:
    """Only the public application ID goes into the server owner's install link."""
    if not re.fullmatch("[1-9][0-9]{16,19}", app_id):
        raise ValueError("Use the numeric public application ID.")
    return (f"https://discord.com/oauth2/authorize?client_id={app_id}&scope=bot&permissions=3072"
            f"&guild_id={target.guild}&disable_guild_select=true")


def plain_text(path: Path) -> str:
    """Import one body locally. Never render HTML, follow links or include headers."""
    with path.open("rb") as source:
        data = source.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError("File too large. Paste just the final text.")
    if path.suffix.lower() == ".txt":
        return data.decode("utf-8-sig")
    if path.suffix.lower() != ".eml":
        raise ValueError("Choose a .txt or .eml file.")
    message = BytesParser(policy=policy.default).parsebytes(data)
    parts = list(message.walk())
    bodies = [part for part in parts if part.get_content_type() == "text/plain"]
    if len(bodies) != 1 or any(p.get_filename() or p.get_content_disposition() == "attachment"
                               or p.get_content_type() not in {"text/plain", "multipart/alternative", "text/html"}
                               for p in parts):
        raise ValueError("Use one plain-text body without attachments, or paste the final text.")
    body = bodies[0].get_content(errors="strict")
    if not isinstance(body, str) or any(p.defects for p in parts):
        raise ValueError("Malformed mail. Paste the final text instead.")
    return body


def request(token: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if payload is not None and not re.fullmatch(r"/channels/[1-9][0-9]{16,19}/messages", path):
        raise ValueError("Only a channel message endpoint can receive a post.")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{30,200}", token):
        raise ValueError("Enter your own bot token from the Discord Developer Portal.")
    headers = {"Authorization": "Bot " + token, "Content-Type": "application/json",
               "User-Agent": "DiscordBot (https://github.com/projectaligned/agentbridge, 1.0)"}
    # A fixed host and no redirects keep the token out of URLs and other services.
    with closing(HTTPSConnection("discord.com", timeout=12)) as conn:
        conn.request("POST" if payload is not None else "GET", "/api/v10" + path,
                     body=None if payload is None else json.dumps(payload), headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("Discord request failed")
        result = json.loads(response.read())
        if not isinstance(result, dict):
            raise OSError("Unexpected response from Discord.")
        return result


def identity(token: str, target: Target) -> Route:
    """A connection check carries no message text."""
    try:
        user = request(token, "/users/@me")
        channel = request(token, f"/channels/{target.channel}")
    except (OSError, HTTPException, ValueError):
        raise ValueError("Check the bot token, installation and channel access.") from None
    if not user.get("bot") or not re.fullmatch(r"[1-9][0-9]{16,19}", str(user.get("id"))):
        raise ValueError("A Discord bot account is required.")
    if (channel.get("guild_id"), channel.get("id"), channel.get("type")) != (target.guild, target.channel, 0):
        raise ValueError("Expected the original server text channel.")
    name = str(channel.get("name") or "")
    if not name.isprintable() or not name:
        raise ValueError("Invalid Discord channel name.")
    return Route(target, str(user["id"]), name)


class Publication:
    """An immutable text snapshot and a single attempt, even when Discord loses its acknowledgment."""

    def __init__(self, text: str, route: Route, draft: Draft | None = None) -> None:
        self._text = checked(text)
        self.route = route
        self.draft = draft
        self.cleanup_needed = False
        self.used = False

    @property
    def text(self) -> str:
        return self._text

    def submit(self, token: str, *, approved: bool) -> str:
        if self.used or approved is not True:
            self.used = True
            raise ValueError("This review is closed.")
        self.used = True
        if token in self.text:
            raise ValueError("Remove the credential from the message.")
        if self.draft:
            self.draft = proposals.claim(self.draft, self.text)
        payload = {"content": self.text, "flags": 4, "allowed_mentions": {"parse": [], "replied_user": False},
                   "nonce": secrets.token_hex(12), "enforce_nonce": True}
        try:
            result = request(token, self.route.target.messages, payload)
            if (result.get("channel_id") == self.route.target.channel and (result.get("author") or {}).get("id") == self.route.bot
                    and re.fullmatch("[1-9][0-9]{16,19}", str(result.get("id")))):
                if self.draft:
                    try:
                        proposals.remove(self.draft)
                    except (OSError, ValueError, sqlite3.Error, RuntimeError):
                        self.cleanup_needed = True
                return self.route.target.link + "/" + str(result["id"])
        except (OSError, HTTPException, ValueError, AttributeError):
            pass
        raise RuntimeError(UNKNOWN)


def choose_draft() -> Draft | None:
    drafts = proposals.inbox()
    if not drafts:
        print("No local proposals.")
        return None
    for index, draft in enumerate(drafts, 1):
        print(f"{index}. {draft.label}")
    choice = input("Open a proposal by number or press Return to cancel > ").strip()
    if not choice:
        return None
    if not choice.isdecimal() or not 1 <= int(choice) <= len(drafts):
        raise ValueError("Choose a proposal number from the list.")
    draft = drafts[int(choice) - 1]
    print(f"\nLocal proposal {draft.id[:8]}\n\n{draft.text}\n\nEnd of proposal.")
    if draft.attempted:
        print(ATTEMPTED)
    prompt = "Type DISCARD to delete or press Return to cancel"
    if not draft.attempted:
        prompt = "Type REVIEW to continue, DISCARD to delete or press Return to cancel"
    decision = input(prompt + " > ")
    if decision == "DISCARD":
        proposals.remove(draft)
    if decision == "REVIEW" and not draft.attempted:
        return draft
    return None


def terminal(path: Path | None, link: str | None, *, inbox: bool = False) -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Run in an interactive terminal for private token entry and local approval.")
    draft = choose_draft() if inbox else None
    if inbox and draft is None:
        return
    target = destination(link or input("Discord channel link > "))
    if draft:
        text = draft.text
    elif path is None:
        print("Paste only your final message. Finish with a line containing just a period.")
        lines = []
        while (line := input()) != ".":
            lines.append(line)
        text = "\n".join(lines)
    else:
        text = plain_text(path)
    text = checked(text)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        token = getpass.getpass("Your Discord bot token (hidden) > ").strip()
    if token and token in text:
        raise ValueError("Remove the credential from the message.")
    post = Publication(text, identity(token, target), draft)
    print(f"\nBot {post.route.bot} → #{post.route.name}\n{target.link}\n\n{post.text}\n")
    approval = "POST " + secrets.token_hex(3)
    if input(f"Type {approval} to publish or press Return to cancel > ") != approval:
        print("Canceled.")
        return
    print("Posted", post.submit(token, approved=True))
    if post.cleanup_needed:
        print("Already posted. Discard the leftover proposal from the inbox.")


def desktop(path: Path | None, link: str | None, *, inbox: bool = False) -> None:
    if tk is None:
        raise ImportError("Tk unavailable")
    try:
        root = tk.Tk()
    except tk.TclError:
        raise ImportError("No graphical display") from None
    root.title("agentbridge")
    if not link:
        root.withdraw()
        link = simpledialog.askstring("agentbridge", "Paste the Discord server channel link", parent=root)
        if not link:
            root.destroy()
            return
        root.deiconify()
    try:
        target = destination(link)
    except ValueError as exc:
        messagebox.showerror("Invalid channel", str(exc), parent=root)
        root.destroy()
        return
    root.minsize(560, 460)
    frame = ttk.Frame(root, padding=22)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(3, weight=1)
    ttk.Label(frame, text="Review a Discord post", font=("Helvetica", 20, "bold")).grid(row=0, column=0, sticky="w")
    ttk.Label(frame, text=target.link).grid(
        row=1, column=0, columnspan=2, sticky="w", pady=(6, 20))
    draft: Draft | None = None
    heading = tk.StringVar(value="Message")
    ttk.Label(frame, textvariable=heading).grid(row=2, column=0, sticky="w")
    editor = tk.Text(frame, width=65, height=13, wrap="word", padx=10, pady=10, undo=False, exportselection=False)
    editor.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=6)
    ttk.Label(frame, text="Your bot token · held in memory for this window only").grid(
        row=4, column=0, columnspan=2, sticky="w", pady=(12, 4))
    secret = ttk.Entry(frame, show="•", exportselection=False)
    secret.grid(row=5, column=0, columnspan=2, sticky="ew")
    status = tk.StringVar(value="Review checks the bot and channel. Only Post sends text.")
    ttk.Label(frame, textvariable=status, wraplength=410).grid(row=6, column=0, sticky="w", pady=(20, 0))

    def replace_editor(body: str, selected: Draft | None) -> None:
        nonlocal draft
        if editor.get("1.0", "end-1c") and not messagebox.askyesno(
            "Replace message?", "This replaces the text in the editor. Unsaved edits will be lost.", parent=root
        ):
            return
        draft = selected
        heading.set(f"Proposal {draft.id[:8]} · edit before review" if draft else "Message")
        status.set("Only Post sends text. Edits stay in this window until then.")
        editor.delete("1.0", "end")
        editor.insert("1.0", body)
        editor.focus_set()

    def open_inbox() -> None:
        assert tk is not None
        try:
            drafts = proposals.inbox()
        except (OSError, ValueError, sqlite3.Error, RuntimeError):
            messagebox.showerror("Inbox unavailable", "Check your local inbox permissions.", parent=root)
            return
        if not drafts:
            messagebox.showinfo("Local proposals", "No proposals waiting for review.", parent=root)
            return
        dialog = tk.Toplevel(root)
        dialog.title("Local proposals · agentbridge")
        dialog.transient(root)
        dialog.grab_set()
        panel = ttk.Frame(dialog, padding=14)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Select a proposal to review locally. Opening sends nothing.").pack(anchor="w")
        items = tk.Listbox(panel, width=78, height=min(10, len(drafts)), exportselection=False)
        bar = ttk.Scrollbar(panel, command=items.yview)
        items.configure(yscrollcommand=bar.set)
        controls = ttk.Frame(panel)
        controls.pack(side="bottom", fill="x")
        bar.pack(side="right", fill="y", pady=12)
        items.pack(fill="both", expand=True, pady=12)
        for item in drafts:
            items.insert("end", item.label)
        items.selection_set(0)

        def choose(discard: bool = False) -> None:
            nonlocal draft
            if not items.curselection():
                return
            item = drafts[items.curselection()[0]]
            if discard:
                warning = ATTEMPTED + "\n\n" if item.attempted else ""
                if draft and draft.id == item.id:
                    warning += "This also clears the open editor and any unsaved edits.\n\n"
                if not messagebox.askyesno("Discard local proposal?", warning + item.text, parent=dialog, default="no"):
                    return
                try:
                    proposals.remove(item)
                except (OSError, ValueError, sqlite3.Error, RuntimeError):
                    messagebox.showerror("Could not discard", "Check local inbox access.", parent=dialog)
                    return
                if draft and item.id == draft.id:
                    draft = None
                    heading.set("Message")
                    editor.delete("1.0", "end")
                status.set("Local proposal discarded.")
                dialog.destroy()
            elif item.attempted:
                messagebox.showinfo("Check Discord", ATTEMPTED + "\n\n" + item.text, parent=dialog)
            else:
                dialog.destroy()
                replace_editor(item.text, item)

        ttk.Button(controls, text="Discard…", command=lambda: choose(True)).pack(side="left")
        ttk.Button(controls, text="Open", command=choose).pack(side="right")
        ttk.Button(controls, text="Close", command=dialog.destroy).pack(side="right", padx=8)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        items.bind("<Double-Button-1>", lambda _: choose())
        items.bind("<Return>", lambda _: choose())
        items.focus_set()

    def load_file() -> None:
        selected = filedialog.askopenfilename(filetypes=[("Email or text", "*.eml *.txt")])
        if not selected:
            return
        try:
            body = plain_text(Path(selected))
        except (OSError, ValueError, LookupError):
            messagebox.showerror("Unable to open file", "Paste the final plain text instead.")
            return
        replace_editor(body, None)

    def editable(note: str) -> None:
        editor.configure(state="normal")
        for control in (button, open_button, inbox_button, secret):
            control.state(["!disabled"])
        status.set(note)

    def failure(reason: str) -> None:
        editable("Text kept for review. No automatic retry.")
        messagebox.showerror("Post not confirmed", reason)

    def background(work: Callable[[], T], done: Callable[[T], None]) -> None:
        # Only the main thread touches Tk. Keep the editor locked through both requests.
        job = pool.submit(work)

        def poll() -> None:
            if not job.done():
                root.after(75, poll)
                return
            try:
                result = job.result()
            except (ValueError, RuntimeError) as exc:
                failure(str(exc))
                return
            except (OSError, HTTPException, LookupError, TypeError, AttributeError, sqlite3.Error):
                failure(UNKNOWN)
                return
            done(result)

        root.after(75, poll)

    def posted(url: str, post: Publication) -> None:
        nonlocal draft
        draft = None
        heading.set("Message")
        editable("Posted to Discord.")
        editor.delete("1.0", "end")
        if post.cleanup_needed:
            url += "\nAlready posted. Discard the leftover proposal from the inbox."
        messagebox.showinfo("Posted", url)

    def confirm(post: Publication, token: str) -> None:
        assert tk is not None
        status.set("Awaiting your decision.")
        panel = tk.Toplevel(root)
        panel.title("Review · agentbridge")
        panel.transient(root)
        ttk.Label(panel, text=f"#{post.route.name}    ·    Bot {post.route.bot}\n{target.link}", padding=14, wraplength=490).pack(anchor="w")
        body = ttk.Frame(panel)
        body.pack(padx=14, fill="both", expand=True)
        preview = tk.Text(body, width=65, height=16, wrap="word", padx=10, pady=10, exportselection=False)
        bar = ttk.Scrollbar(body, command=preview.yview)
        preview.insert("1.0", post.text)
        preview.configure(state="disabled", yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        preview.pack(side="left", fill="both", expand=True)
        controls = ttk.Frame(panel, padding=14)
        controls.pack(fill="x")

        def cancel() -> None:
            panel.destroy()
            editable("Nothing sent.")

        def approve() -> None:
            panel.destroy()
            status.set("Posting…")
            background(lambda: post.submit(token, approved=True), lambda url: posted(url, post))

        back = ttk.Button(controls, text="Back to edit", command=cancel)
        back.pack(side="left")
        ttk.Button(controls, text="Post to Discord", command=approve).pack(side="right")
        panel.protocol("WM_DELETE_WINDOW", cancel)
        panel.bind("<Escape>", lambda _: cancel())
        back.focus_set()

    def review() -> None:
        try:
            text = checked(editor.get("1.0", "end-1c"))
            token = secret.get().strip()
            if token and token in text:
                raise ValueError("Remove the credential from the message.")
        except ValueError as exc:
            failure(str(exc))
            return
        editor.configure(state="disabled")
        for control in (button, open_button, inbox_button, secret):
            control.state(["disabled"])
        status.set("Checking bot and channel…")
        background(lambda: identity(token, target), lambda route: confirm(Publication(text, route, draft), token))

    sources = ttk.Frame(frame)
    sources.grid(row=2, column=1, sticky="e")
    inbox_button = ttk.Button(sources, text="Proposals…", command=open_inbox)
    inbox_button.pack(side="left", padx=(0, 6))
    open_button = ttk.Button(sources, text="Open email…", command=load_file)
    open_button.pack(side="left")
    button = ttk.Button(frame, text="Review…", command=review)
    button.grid(row=6, column=1, sticky="e", pady=(20, 0))
    if path:
        editor.insert("1.0", plain_text(path))
    if inbox:
        root.after_idle(open_inbox)
    editor.focus_set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", metavar="URL", help="server channel link (otherwise prompted locally)")
    parser.add_argument("--invite", metavar="PUBLIC_APP_ID", help="print a public bot install link and exit")
    parser.add_argument("--terminal", action="store_true", help="use an interactive terminal instead of Tk")
    parser.add_argument("--inbox", action="store_true", help="choose a saved local proposal")
    parser.add_argument("file", type=Path, nargs="?", help="optional local .eml or .txt file")
    args = parser.parse_args()
    if args.inbox and (args.file or args.invite):
        parser.error("--inbox cannot be used with a file or --invite")
    try:
        if args.invite:
            target = destination(args.channel or input("Discord channel link > "))
            print(invite(args.invite, target))
        elif args.terminal:
            terminal(args.file, args.channel, inbox=args.inbox)
        else:
            try:
                desktop(args.file, args.channel, inbox=args.inbox)
            except ImportError:
                print("Tk unavailable. Using terminal mode.")
                terminal(args.file, args.channel, inbox=args.inbox)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("Canceled. Check the channel if posting had already started.") from None
    except (OSError, ValueError, RuntimeError, LookupError, getpass.GetPassWarning, sqlite3.Error) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
