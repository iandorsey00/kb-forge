"""Check and install stable Git releases on explicit request."""

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess

SOURCE_ROOT = Path(__file__).resolve().parent.parent
RELEASES_URL = "https://github.com/iandorsey00/kb-forge/releases"


def git(root, *args, timeout=45, background=False):
    options = ["-c", "core.longpaths=true"] if os.name == "nt" else []
    try:
        result = subprocess.run(
            ["git", *options, "-C", str(root), *args],
            env={
                **os.environ,
                "GIT_TERMINAL_PROMPT": "0",
                **(
                    {"GCM_INTERACTIVE": "never", "SSH_ASKPASS_REQUIRE": "never"}
                    if background
                    else {}
                ),
            },
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError as error:
        raise ValueError(
            "Install Git and add it to PATH to update a checkout."
        ) from error
    except subprocess.TimeoutExpired as error:
        raise ValueError(
            "Git did not finish in time. Check the checkout before retrying."
        ) from error
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise ValueError(
            f"Git could not {args[0]}: {detail}"
            if detail
            else f"Git could not {args[0]}."
        )
    return result.stdout.strip()


def upstream_branch(root):
    if not (root / ".git").exists():
        raise ValueError(
            f"This installation has no Git checkout. Download the new version from {RELEASES_URL} "
            "into a separate folder and open your existing collection by path. Keep the old folder "
            "until you have backed up the collection and verified it in the new version."
        )
    if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root.resolve():
        raise ValueError("Open KB Forge from the root of its own Git checkout.")
    branch = git(root, "branch", "--show-current")
    if not branch:
        raise ValueError("Switch to a local branch before updating.")
    try:
        upstream = git(root, "rev-parse", "--symbolic-full-name", "@{upstream}")
        remote = git(root, "config", "--get", f"branch.{branch}.remote")
    except ValueError as error:
        raise ValueError(
            f"Branch {branch} has no configured remote upstream. Use a clone that tracks the "
            "project's main branch, or configure this branch's intended upstream in Git."
        ) from error
    if not upstream.startswith("refs/remotes/") or remote == ".":
        raise ValueError("Configure an upstream remote branch before updating.")
    return branch, remote, upstream

@dataclass(frozen=True)
class StableUpdate:
    before: str
    target: str
    tag: str
    dependencies: tuple[str, ...]
    standards_changed: bool


STABLE_TAG = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", re.ASCII)
DEPENDENCY_FILES = {"requirements-import.txt", "requirements-network.txt",
                    "requirements-pdf.txt", "package.json", "package-lock.json"}
STANDARDS_FILES = {"kbforge/migrate.py", "kbforge/repository.py",
                   "docs/standard.md", "docs/standard.zh-CN.md"}


def stable_update(root=SOURCE_ROOT, *, background=False, installed=None):
    """Find stable tags published by the configured remote on its upstream branch."""
    branch, remote, upstream = upstream_branch(root)
    checkout = git(root, "rev-parse", "HEAD")
    before = installed or checkout
    remote_branch = git(root, "config", "--get", f"branch.{branch}.merge")
    if not remote_branch.startswith("refs/heads/"):
        raise ValueError("Configure an upstream Git branch before checking for stable releases.")
    # Keep these refs separate from local tags and tags fetched from other remotes.
    namespace = "refs/kbforge/update/" + sha256(remote.encode()).hexdigest() + "/tags"
    try:
        git(root, "fetch", "--no-tags", "--no-write-fetch-head", "--prune", "--",
            remote, remote_branch, f"+refs/tags/*:{namespace}/*",
            timeout=10 if background else 45, background=background)
    except ValueError as error:
        raise ValueError(f"Could not check for stable releases. Check the Git connection and credentials. {error}") from error
    if git(root, "rev-parse", "HEAD") != checkout or git(root, "branch", "--show-current") != branch:
        raise ValueError("The checkout changed while fetching. Review the changes and retry.")
    filters = git(root, "for-each-ref", f"--merged={upstream}", "--format=%(refname)", namespace)
    releases = []
    for reference in filters.splitlines():
        tag = reference.rsplit("/", 1)[-1]
        if match := STABLE_TAG.fullmatch(tag):
            releases.append((tuple(map(int, match.groups())), tag, reference))
    if not releases:
        return None
    _, tag, reference = max(releases)
    target = git(root, "rev-parse", "--verify", f"{reference}^{{commit}}")
    if target == before:
        return None
    if git(root, "merge-base", before, target) != before:
        raise ValueError("The checkout has commits outside its upstream stable release. "
                         "Switch to a stable checkout or reconcile the branch in Git before updating.")
    files = set(git(root, "diff", "--name-only", before, target, "--").splitlines())
    return StableUpdate(before, target, tag, tuple(sorted(files & DEPENDENCY_FILES)),
                        bool(files & STANDARDS_FILES))


def update_available(root=SOURCE_ROOT):
    """Refresh remote release refs without mutating the checked-out files."""
    try:
        return stable_update(root, background=True) is not None
    except (OSError, ValueError):
        return False


def update_checkout(root=SOURCE_ROOT, *, expected=None):
    """Install only a verified stable fast-forward on explicit request."""
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError(
            "Tracked checkout changes block the update. Review them with git status --short "
            "and set aside your changes before retrying."
        )
    branch, _, _ = upstream_branch(root)
    before = git(root, "rev-parse", "HEAD")
    release = stable_update(root)
    if expected is not None and (release is None or release.target != expected):
        raise ValueError("The available stable release changed. Check the update again before installing.")
    if release is None:
        return None
    if (release.before != before or git(root, "rev-parse", "HEAD") != before
            or git(root, "branch", "--show-current") != branch
            or git(root, "status", "--porcelain", "--untracked-files=no")):
        raise ValueError("The checkout changed while fetching. Review the changes and retry.")
    try:
        git(root, "merge", "--ff-only", "--no-overwrite-ignore", release.target)
    except ValueError as error:
        raise ValueError(f"Could not apply the stable release. {error}") from error
    return before[:12], release.target[:12]
