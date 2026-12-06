"""Download two bot scripts from GitHub and open each one in its own
Command Prompt tab (Windows Terminal), or its own cmd window if Windows
Terminal isn't installed.

Each bot gets its own console, so you can watch both live, and a crash or
Ctrl+C in one never touches the other. The tab stays open after a bot stops
so you can read any error.

Usage:
    python run_bots.py                 # uses SCRIPT_URLS below
    python run_bots.py URL1 URL2       # or pass your own URLs
    python run_bots.py --dry-run       # download + prepare, but don't open windows
"""
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlparse

import requests

SCRIPT_URLS = [
    "https://raw.githubusercontent.com/donovanbaraka25-sys/100/refs/heads/main/over3_for_25_1s_index.py",
    "https://raw.githubusercontent.com/donovanbaraka25-sys/100/refs/heads/main/over3%20for%2025%20index.py",
]

GITHUB_TOKEN = None  # only needed if the repo is private

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BOTS_DIR = os.path.join(BASE_DIR, "bots")  # downloaded scripts are saved here


def batch_escape(value: str) -> str:
    """Escape percent signs for literal paths/titles inside a .bat file."""
    return str(value).replace("%", "%%")


def to_raw_url(url: str) -> str:
    """Turn a github.com/.../blob/... URL into a raw.githubusercontent.com URL."""
    parsed = urlparse(url)
    if parsed.netloc != "github.com":
        return url  # already raw (or another host): use as-is

    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 5 and parts[2] == "blob":
        owner, repo, _, branch = parts[:4]
        file_path = "/".join(parts[4:])
        return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{file_path}"

    raise ValueError(f"Unsupported GitHub file URL format: {url}")


def fetch(url: str, token: str | None = None, timeout: int = 15, retries: int = 3) -> str:
    """Download one file's text, retrying a few times on network errors."""
    raw_url = to_raw_url(url)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            response = requests.get(raw_url, headers=headers, timeout=timeout)
            response.raise_for_status()
            return response.text
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(attempt)
    assert last_exc is not None
    raise last_exc


def write_bat(title: str, script_path: str) -> str:
    """Create a small .bat that runs the bot and keeps the window open afterwards."""
    bat_path = os.path.splitext(script_path)[0] + ".bat"
    safe_title = "".join(
        ch if ch.isalnum() or ch in " ._-" else "_"
        for ch in title
    ).strip() or "bot"
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "set PYTHONIOENCODING=utf-8",
        f"title {batch_escape(safe_title)}",
        f'cd /d "{batch_escape(BASE_DIR)}"',
        f'"{batch_escape(sys.executable)}" -u "{batch_escape(script_path)}"',
        "set BOT_EXIT=%errorlevel%",
        "echo.",
        f"echo [{batch_escape(safe_title)}] Bot stopped with exit code %BOT_EXIT%.",
        "pause",
    ]
    with open(bat_path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")
    return bat_path


def open_in_windows_terminal(bats: list[tuple[str, str]], dry_run: bool) -> bool:
    """Open every bot as a tab in one Windows Terminal window. Returns False if wt is unavailable."""
    wt = shutil.which("wt")
    if not wt and not dry_run:
        return False
    cmd = [wt or "wt"]
    for i, (title, bat) in enumerate(bats):
        if i:
            cmd.append(";")  # wt's separator between tab commands
        cmd += ["new-tab", "--title", title, bat]
    if dry_run:
        print("Would run:", subprocess.list2cmdline(cmd))
        return True
    try:
        subprocess.Popen(cmd)
        return True
    except OSError:
        return False


def open_in_separate_windows(bats: list[tuple[str, str]], dry_run: bool) -> None:
    """Fallback: one classic cmd window per bot."""
    for title, bat in bats:
        if dry_run:
            print(f"Would open a new cmd window for {title}: {bat}")
            continue
        subprocess.Popen(
            ["cmd.exe", "/k", "call", bat],
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )


def pause_if_interactive(message: str = "\nPress Enter to exit...") -> None:
    try:
        input(message)
    except EOFError:
        pass


def main() -> None:
    args = sys.argv[1:]
    dry_run = "--dry-run" in args
    urls = [a for a in args if a != "--dry-run"] or SCRIPT_URLS

    is_windows = os.name == "nt"
    if not is_windows and not dry_run:
        print("[!] This system cannot open Windows Command Prompt tabs.")
        print("[i] I'll still download and prepare the scripts; run this launcher on Windows to open them.")

    os.makedirs(BOTS_DIR, exist_ok=True)

    # 1) Download both files at the same time.
    with ThreadPoolExecutor(max_workers=len(urls)) as pool:
        futures = [(url, pool.submit(fetch, url, GITHUB_TOKEN)) for url in urls]

    # 2) Save each one and create its .bat launcher.
    bats: list[tuple[str, str]] = []
    failed = False
    for index, (url, future) in enumerate(futures, start=1):
        # Decode %20 before using the URL filename locally. Keeping %20 in a
        # .bat command can trigger CMD percent-variable expansion.
        title = os.path.basename(unquote(urlparse(url).path)) or f"script_{index}"
        try:
            source = future.result()
        except Exception as exc:
            failed = True
            print(f"[{title}] FETCH FAILED: {exc}")
            continue

        script_path = os.path.join(BOTS_DIR, f"{index}_{title}")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(source)
        bats.append((title, write_bat(title, script_path)))
        print(f"[{title}] Fetched ({len(source)} chars) -> {script_path}")

    if not bats:
        print("\nNothing to run.")
        pause_if_interactive()
        return

    if not is_windows and not dry_run:
        print(f"\nPrepared {len(bats)} / {len(urls)} scripts in: {BOTS_DIR}")
        if failed:
            pause_if_interactive()
        return

    # 3) Open each bot in its own tab (or window).
    if not open_in_windows_terminal(bats, dry_run):
        print("Windows Terminal (wt) not found - opening separate cmd windows instead.")
        open_in_separate_windows(bats, dry_run)

    print(f"\nOpened {len(bats)} / {len(urls)} bots in separate tabs.")
    if failed:
        pause_if_interactive()


if __name__ == "__main__":
    main()
