"""Governed preflight for a managed, portable publication."""
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

from .importing import digest
from .publishing import site_editions
from .repository import Repository
from .site_release import (active_release, changes_between, destination_for, export_html,
                           load_release, publish_to, verify_release_files)

POLICY = {
    "missing_review_dates": "Set a review date.",
    "overdue_reviews": "Review is overdue.",
    "outdated_translations": "Translation is outdated.",
}
STALE = "The collection or active release changed after preflight. No release was activated. Run preflight again."


def publication_policy(config):
    policy = config.get("publication_policy", {})
    if not isinstance(policy, dict) or any(
        key not in POLICY or value not in ("warn", "block") for key, value in policy.items()
    ):
        raise ValueError("In publication_policy, set missing_review_dates, overdue_reviews, or outdated_translations to warn or block.")
    return policy


@dataclass
class Preflight:
    current: str | None
    signature: str
    changes: list
    findings: list

    @property
    def blocked(self):
        return any(level == "Error" for level, _, _ in self.findings)


def fingerprint(repo, target, current, editions, pdf, api):
    branding = []
    for path in sorted(repo.path("branding").glob("*")):
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as stream:
                branding.append((path.name, file_digest(stream, "sha256").hexdigest()))
    return digest([str(target), current, repo.config, list(editions.values()), pdf, api, branding])


def readiness(repo):
    policy = publication_policy(repo.config)
    findings = []
    for level, path, message in repo.validate(publication=True):
        if level == "Info":
            continue
        if message.startswith("Mermaid diagram:") or any(
            policy.get(key) == "block" and message.startswith(prefix) for key, prefix in POLICY.items()
        ):
            level = "Error"
        findings.append((level, path, message))
    return findings


def require_ready(findings):
    for level, path, message in findings:
        if level == "Error":
            raise ValueError(f"Publication is blocked. {path}: {message} Run preflight or validation before publishing.")


def inspect(repo, name, *, pdf, api, render=True):
    target = destination_for(repo, name)
    current = active_release(target)
    previous = load_release(target, current)[1].get("editions", []) if current else []
    sources = {(path.parent.name, path.stem): meta for path, meta, _, error in repo.scan() if not error}
    findings = readiness(repo)
    try:
        editions = site_editions(repo, pdf, strict=True)
    except (OSError, ValueError, KeyError, TypeError) as error:
        findings.append(("Error", "kbforge.yaml", str(error)))
        editions = {}
    changes = []
    for kind, edition in changes_between(editions.values(), previous):
        metadata = sources.get((edition["id"], edition["language"]), {})
        if kind == "removed" and metadata.get("status") == "retired":
            kind = "retired"
        changes.append((kind, edition, bool(edition.get("translation_of") or metadata.get("translation_of"))))
    signature = fingerprint(repo, target, current, editions, pdf, api)
    plan = Preflight(current, signature, changes, findings)
    if render and not plan.blocked:
        try:
            with TemporaryDirectory(prefix="kbforge-preflight-") as temporary:
                site = Path(temporary) / "site"
                export_html(repo, site, include_pdfs=pdf, include_api=api, published=editions)
                verify_release_files(site)
        except (OSError, ValueError, KeyError, TypeError) as error:
            correction = str(error)
            if "Could not export PDF for " in correction:
                for edition in editions.values():
                    identity = f"{edition['id']} ({edition['language']})"
                    if identity in correction:
                        location = f"articles/{edition['id']}/{edition['language']}.md"
                        break
                else:
                    location = "kbforge.yaml"
            else:
                location = "kbforge.yaml"
            findings.append(("Error", location, correction))
    return plan


def apply(repo, name, *, pdf, api, expected):
    loaded = Repository(repo.root)
    plan = inspect(loaded, name, pdf=pdf, api=api, render=False)
    if plan.signature != expected:
        raise ValueError(STALE)
    require_ready(plan.findings)
    target = destination_for(loaded, name)

    def verify(current, editions):
        live = Repository(repo.root)
        if fingerprint(live, target, current, editions, pdf, api) != expected:
            raise ValueError(STALE)

    return publish_to(loaded, target, include_pdfs=pdf, include_api=api, apply=True, verify=verify)
