"""Operator-only summary controls. No browser routes or direct database writes."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path


def control(action, language):
    key = os.environ["KNOWLEDGE_INDEX_KEY"]
    payload = dict(action=action, language=language)
    if action in ("start", "resume", "retry", "inspect"):
        from kbforge.repository import Repository
        from kbforge.chat_feed import review
        root = Path(os.environ["KBFORGE_CHAT_COLLECTION"])
        if not root.is_absolute():
            raise ValueError()
        payload["documents"] = list(review(Repository(root), language, os.getenv("KBFORGE_CHAT_DRAFTS") == "1", []))
    client = HTTPConnection("127.0.0.1", int(os.getenv("KNOWLEDGE_PORT","8777")), timeout=600)
    try:
        client.request("POST", "/v1/index", json.dumps(payload, ensure_ascii=False).encode(),
                       {"Authorization":"Bearer "+key, "Content-Type":"application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError()
        print(json.dumps(json.loads(response.read(16384))))
    finally:
        client.close()
