"""Download two bot scripts from GitHub and run each one in its own
Command Prompt tab (Windows Terminal), or its own console window if Windows
Terminal isn't installed.

Nothing is saved to disk: each tab runs this same launcher in "--run" mode,
which downloads the script into memory and executes it from there.

Usage:
    python run_bots.py                 # uses SCRIPT_URLS below
    python run_bots.py URL1 URL2       # or pass your own URLs
    python run_bots.py --dry-run       # show what would open, but don't open it
"""
import os
import shutil
import subprocess
import sys
import time
import traceback
from urllib.parse import urlparse

import requests

SCRIPT_URLS = [
    "https://raw.githubusercontent.com/donovanbaraka25-sys/100/refs/heads/main/over100.py",
    "https://raw.githubusercontent.com/donovanbaraka25-sys/100/refs/heads/main/under100.py",
]

GITHUB_TOKEN = None  # only needed if the repo is private

SELF = os.path.abspath(__file__)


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


def title_for(url: str, index: int) -> str:
    return os.path.basename(urlparse(url).path) or f"script_{index}"


# ---------------------------------------------------------------- run mode
def run_in_memory(url: str) -> None:
    """Runs inside each tab: download the script into memory and execute it."""
    title = title_for(url, 0)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        os.system(f"title {title}")
    except Exception:
        pass

    try:
        source = fetch(url, GITHUB_TOKEN)
        print(f"[{title}] Fetched ({len(source)} chars), running from memory...\n")
        code = compile(source, title, "exec")
        sys.argv = [title]
        namespace = {"__name__": "__main__", "__file__": title, "__builtins__": __builtins__}
        exec(code, namespace)
        print(f"\n[{title}] Bot finished.")
    except KeyboardInterrupt:
        print(f"\n[{title}] Stopped by Ctrl+C.")
    except SystemExit as exc:
        print(f"\n[{title}] Bot exited with code {exc.code}.")
    except Exception:
        print(f"\n[{title}] Bot crashed:\n")
        traceback.print_exc()

    try:
        input("\nPress Enter to close this tab...")
    except (EOFError, KeyboardInterrupt):
        pass


# ------------------------------------------------------------ launcher mode
def open_in_windows_terminal(jobs: list[tuple[str, str]], dry_run: bool) -> bool:
    """Open every bot as a tab in one Windows Terminal window. Returns False if wt is unavailable."""
    wt = shutil.which("wt")
    if not wt and not dry_run:
        return False
    cmd = [wt or "wt"]
    for i, (title, url) in enumerate(jobs):
        if i:
            cmd.append(";")  # wt's separator between tab commands
        cmd += ["new-tab", "--title", title, sys.executable, "-u", SELF, "--run", url]
    if dry_run:
        print("Would run:", subprocess.list2cmdline(cmd))
        return True
    try:
        subprocess.Popen(cmd)
        return True
    except OSError:
        return False


def open_in_separate_windows(jobs: list[tuple[str, str]], dry_run: bool) -> None:
    """Fallback: one classic console window per bot."""
    for title, url in jobs:
        cmd = [sys.executable, "-u", SELF, "--run", url]
        if dry_run:
            print(f"Would open a new console for {title}: {subprocess.list2cmdline(cmd)}")
            continue
        subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_CONSOLE)


def main() -> None:
    args = sys.argv[1:]

    # Hidden mode used by each tab.
    if args and args[0] == "--run":
        run_in_memory(args[1])
        return

    dry_run = "--dry-run" in args
    urls = [a for a in args if a != "--dry-run"] or SCRIPT_URLS

    if os.name != "nt" and not dry_run:
        print("This launcher opens Command Prompt tabs, so it needs Windows.")
        return

    jobs = [(title_for(url, i), url) for i, url in enumerate(urls, start=1)]

    if not open_in_windows_terminal(jobs, dry_run):
        print("Windows Terminal (wt) not found - opening separate console windows instead.")
        open_in_separate_windows(jobs, dry_run)

    print(f"Opened {len(jobs)} bots in separate tabs. Nothing was saved to disk.")


if __name__ == "__main__":
    main()
