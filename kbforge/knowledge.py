"""Local, advisory checks for the published knowledge feed."""
from collections import Counter
from hashlib import sha256
import re
from urllib.parse import unquote, urlsplit

from .presentation import presentation
from .publication import readiness
from .publishing import contents_options, render_body_parts
from .site_api import ArticleText


class Inspection(ArticleText):
    def __init__(self):
        super().__init__()
        self.targets = set()
        self.references = []

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if anchor := dict(attrs).get("id"):
            self.targets.add(anchor)
        if tag == "a":
            url = urlsplit(dict(attrs).get("href", ""))
            if not url.scheme and not url.netloc and url.fragment:
                self.references.append((url.path, unquote(url.fragment)))


def knowledge_report(repo):
    validation = {"Error": [], "Warning": []}
    for severity, path, message in readiness(repo):
        validation[severity].append(dict(path=path, message=message))
    findings = {"Warning": [], "Info": []}
    articles = set()
    statuses = Counter(published=0, draft=0, retired=0)
    languages = Counter()
    coverage = Counter(with_products=0, with_text=0, without_text=0, failed=0)
    seen = {}
    targets = {}
    references = []
    unclassified = []

    def advise(path, code, message, severity="Warning"):
        findings[severity].append(dict(path=path, code=code, message=message))

    for path, metadata, body, error in repo.scan():
        articles.add(path.parent.name)
        status = metadata.get("status")
        if error or status not in ("published", "draft", "retired"):
            statuses["unknown"] += 1
            continue
        statuses[status] += 1
        if status != "published":
            continue
        languages[path.stem] += 1
        relative = path.relative_to(repo.root).as_posix()
        products = metadata.get("products")
        if isinstance(products, list) and any(isinstance(p, str) and p.strip() for p in products):
            coverage["with_products"] += 1
        else:
            unclassified.append(relative)
        inspection = Inspection()
        template = presentation(repo, metadata)
        try:
            render_body_parts(
                repo, path, body, lambda target: target.relative_to(repo.root).as_posix(),
                strict_diagrams=True, knowledge=inspection, **contents_options(repo, template),
                hide_generated_captions=template.get("presentation", "article") != "article",
            )
        except (OSError, ValueError) as exc:
            coverage["failed"] += 1
            advise(relative, "extraction", f"Check rendering before indexing. {exc}")
            continue
        targets[relative] = inspection.targets
        references.extend((relative, link or relative, anchor) for link, anchor in inspection.references)
        sections = inspection.sections
        prose = " ".join(" ".join(section["text"].split()) for section in sections).strip()
        count = sum(c.isalnum() for c in prose)
        coverage["with_text" if count else "without_text"] += 1
        if count < 40:
            advise(relative, "short_text", f"Only {count} letters or digits outside headings. Check text and image coverage.")
        if not any(s["level"] and any(c.isalnum() for c in s["heading"]) for s in sections):
            advise(relative, "structure", "Add a descriptive section heading if the article covers separate topics.", "Info")
        if any(not alt or re.fullmatch(r"(?:image|figure|page|图|第)\s*\d*\s*页?|\S+\.(?:png|jpe?g|svg|webp|gif)", alt, re.I)
               for alt in inspection.images):
            advise(relative, "image", "Describe the information conveyed by each non-decorative image.")
        if count:
            digest = sha256(prose.encode()).digest()
            if digest in seen:
                advise(relative, "duplicate", f"Compare identical section text with {seen[digest]} before indexing.", "Info")
            else:
                seen[digest] = relative
    if coverage["with_products"]:
        for path in unclassified:
            advise(path, "products", "Associate products if this edition is product-specific.", "Info")
    for path, target, anchor in references:
        if target in targets and anchor not in targets[target]:
            advise(path, "fragment", f"Check missing anchor #{anchor} in {target}.")
    return dict(total_articles=len(articles), editions=statuses, published_languages=languages,
                published_coverage=coverage, validation=validation, advisory=findings)
