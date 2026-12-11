"""Bounded timing evidence for two browser workflows using synthetic collections."""

from contextlib import contextmanager
from functools import wraps
from itertools import count
import json
import logging
import os
from pathlib import Path
import platform
from threading import Condition
from time import monotonic
from unittest.mock import patch

from kbforge import diagrams

TARGETS = {
    "test_governance_dashboard_review_bulk_history_and_publication",
    "test_insert_preview_and_save_mermaid_and_uploaded_svg",
}


class BrowserEvidence(logging.Handler):
    def __init__(self, folder):
        super().__init__(logging.DEBUG)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "browser-diagnostics.jsonl"
        self.started = monotonic()
        self.changed = Condition()
        self.sequence = count()
        self.requests = 0
        self.event("environment", system=platform.system(), architecture=platform.machine(),
                   cpus=os.cpu_count(), python=platform.python_version(), hosted=os.environ.get("GITHUB_ACTIONS") == "true")

    @classmethod
    def install(cls, test):
        if test._testMethodName not in TARGETS:
            return None
        folder = getattr(test, "artifact_dir", None)
        if not folder:
            if not (root := os.getenv("KBFORGE_BROWSER_EVIDENCE")):
                return None
            folder = Path(root) / test._testMethodName
        recorder = cls(folder)

        from kbforge import pdf, publication, publishing

        for module, method, stage in (
            (publication, "inspect", "publication.inspect"),
            (publication, "readiness", "publication.validate"),
            (publication, "export_html", "publication.generate"),
            (publication, "verify_release_files", "publication.verify"),
            (publishing, "export_pdf", "pdf.export"),
            (pdf, "publication_fonts", "pdf.fonts"),
        ):
            test.enterContext(patch.object(module, method, recorder.instrument(getattr(module, method), stage)))
        if pdf.pdf_available():
            from kbforge import pdf_fonts, pdf_renderer

            test.enterContext(patch.object(pdf_renderer, "render_pdf", recorder.instrument(pdf_renderer.render_pdf, "pdf.layout")))
            test.enterContext(patch.object(pdf_fonts, "register_face", recorder.instrument(pdf_fonts.register_face, "pdf.font-register")))
        logger = diagrams.TIMING
        test.addCleanup(logger.setLevel, logger.level)
        test.addCleanup(logger.removeHandler, recorder)
        logger.setLevel(logging.DEBUG)
        logger.addHandler(recorder)
        return recorder

    def event(self, stage, **fields):
        entry = {"elapsed_ms": round((monotonic() - self.started) * 1000), "stage": stage, **fields}
        with self.changed, self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=True) + "\n")

    def emit(self, record):
        # The renderer logger emits only fixed stage labels, numeric timings, and exit status.
        self.event("diagram", detail=record.getMessage())

    @contextmanager
    def measure(self, stage):
        span = next(self.sequence)
        self.event(stage, span=span, outcome="started")
        try:
            yield
        except Exception as error:
            self.event(stage, span=span, outcome="error", error_type=type(error).__name__)
            raise
        else:
            self.event(stage, span=span, outcome="finished")

    def instrument(self, function, stage):
        @wraps(function)
        def measured(*args, **kwargs):
            with self.measure(stage):
                return function(*args, **kwargs)
        return measured

    @contextmanager
    def request(self, route):
        with self.changed:
            self.requests += 1
        try:
            with self.measure("http" + route):
                yield
        finally:
            with self.changed:
                self.requests -= 1
                self.changed.notify_all()

    def finish(self):
        # Preserve the renderer outcome for a request still running after a browser assertion failed.
        with self.changed:
            settled = self.changed.wait_for(lambda: not self.requests, timeout=diagrams.RENDER_PROCESS_TIMEOUT + 2)
        self.event("capture-finished", outstanding_requests=not settled)
