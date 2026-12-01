"""The versioned, published-only documentation feed in a static site."""

from hashlib import sha256
import json

API_VERSION = 1
CATALOG_PATH = "api/v1/catalog.json"


def document_path(edition):
    return f"api/v1/articles/{edition['id']}/{edition['language']}.json"


def api_files(manifest):
    """List API paths after the caller has validated the manifest editions."""
    if manifest.get("api_version") == API_VERSION:
        yield CATALOG_PATH
        yield from (document_path(edition) for edition in manifest["editions"])


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_document(destination, edition, metadata, groups, text):
    record = {
        key: edition[key]
        for key in ("id", "language", "title", "revision", "html", "pdf")
        if key in edition
    }
    record["groups"] = groups
    for key in ("description", "updated_on"):
        if isinstance(value := metadata.get(key), str) and value:
            record[key] = value
    document = {**record, "text": text}
    relative = document_path(edition)
    path = destination / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json_bytes(document)
    path.write_bytes(data)
    return {
        **record,
        "document": relative,
        "sha256": sha256(data).hexdigest(),
    }


def write_catalog(destination, entries, release):
    path = destination / CATALOG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    catalog = {"version": API_VERSION, "articles": entries}
    if release and (release_id := release.get("release_id")):
        catalog["release_id"] = release_id
    path.write_bytes(json_bytes(catalog))
