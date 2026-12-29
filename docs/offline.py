"""Read one trusted local KB Forge publication. No packages or network required."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import quote


def read(site, relative):
    path = (site / relative).resolve()
    if path != site / relative or not path.is_file():
        raise FileNotFoundError("Missing or linked publication file")
    return path.read_bytes()


def synchronize(site, cache):
    """Single writer. Store the exact verified JSON strings in a private snapshot."""
    site = site.resolve()
    if cache.resolve().is_relative_to(site):
        raise ValueError("Keep the private cache outside the site")
    previous = json.loads(cache.read_bytes())["kbforge_documents"] if cache.exists() else {}
    catalog = "api/v1/catalog.json"
    before = read(site, catalog)
    feed = json.loads(before)
    if type(feed.get("version")) is not int or feed["version"] != 1 or not isinstance(feed["articles"], list):
        raise ValueError("Unknown catalog")
    documents = {}
    index = {}
    for entry in feed["articles"]:
        key = entry["id"], entry["language"]
        if key in index or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", s) for s in key):
            raise ValueError("Invalid or duplicate edition")
        path = f"api/v1/articles/{key[0]}/{key[1]}.json"
        if path != entry["document"]:
            raise ValueError("Unexpected edition path")
        raw = previous.get(path, "").encode("utf-8")
        digest = entry["sha256"]
        if not raw or sha256(raw).hexdigest() != digest:
            raw = read(site, path)
            if sha256(raw).hexdigest() != digest:
                raise ValueError("Edition hash mismatch")
        document = json.loads(raw.decode("utf-8"))
        if not isinstance(document["text"], str) or any(
            document[field] != entry[field] for field in ("id", "language", "title", "revision", "html", "groups")
        ):
            raise ValueError("Catalog and edition disagree")
        stem = f"articles/{key[0]}/{key[1]}"
        if (document["html"] != stem + ".html" or document.get("pdf") != entry.get("pdf")
                or ("pdf" in document and document["pdf"] != stem + ".pdf")):
            raise ValueError("Unexpected publication link")
        documents[path] = raw.decode("utf-8")
        index[key] = (digest, document)
    if read(site, catalog) != before:
        raise ValueError("Publication changed during sync")
    stream = NamedTemporaryFile(dir=cache.parent, delete=False)
    staged = Path(stream.name)
    try:
        with stream:
            stream.write(json.dumps({"kbforge_documents": documents}, ensure_ascii=False).encode())
        staged.replace(cache)
    finally:
        staged.unlink(missing_ok=True)
    return index


def evidence(record, section_id):
    digest, article = record
    section, = (s for s in article.get("sections", []) if s["id"] == section_id)
    if not section["text"].strip():
        raise ValueError("Choose a section with evidence")
    # The host keeps the excerpt and provenance. Only citation goes to the provider response.
    label = " / ".join(section["heading_path"])
    citation = dict(articleId=article["id"], language=article["language"],
                    revision=str(article["revision"]), title=article["title"],
                    section=f"{label} [{section_id}]" if label else f"[{section_id}]")
    return dict(citation=citation, excerpt=section["text"], sha256=digest,
                html=article["html"] + "#" + quote(section["anchor"], safe=""),
                pdf=article.get("pdf"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("article")
    parser.add_argument("language")
    parser.add_argument("section")
    args = parser.parse_args()
    snapshot = synchronize(args.site, args.cache)
    result = evidence(snapshot[args.article, args.language], args.section)
    print(json.dumps(result, ensure_ascii=False, indent=2))
