"""Run local PDF tools with a bounded output pipe and cancellable process lifetime."""

from contextlib import suppress
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Thread

from ._pdf_worker import ISOLATION_ERROR, MEMORY_EXCEEDED

MAX_DIAGNOSTICS = 16 * 1024


def pdf_tool(program, arguments, *, label, check, limit, source=None, cwd=None):
    check()
    command = [sys.executable, "-I", str(Path(__file__).with_name("_pdf_worker.py")), program, *arguments]
    with subprocess.Popen(
        command, stdin=source if source is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=os.name != "nt",
        cwd=cwd,
        env={**os.environ, "LC_ALL": "C", "LANG": "C", "OMP_THREAD_LIMIT": "1"},
    ) as child:
        output = {}

        def capture(name, pipe, maximum):
            try:
                output[name] = pipe.read(maximum + 1)
            except OSError:
                output[name] = None

        pipes = [("data", child.stdout, limit), ("diagnostics", child.stderr, MAX_DIAGNOSTICS)]
        readers = []
        try:
            for pipe in pipes:
                reader = Thread(target=capture, args=pipe)
                reader.start()
                readers.append(reader)
            while child.poll() is None or any(reader.is_alive() for reader in readers):
                check()
                if any(len(output.get(name) or b"") > maximum for name, _, maximum in pipes):
                    raise ValueError(f"{label} exceeded the conversion output limit. Split the PDF into smaller files.")
                for reader in readers:
                    if reader.is_alive():
                        reader.join(timeout=0.025)
                if child.poll() is None:
                    with suppress(subprocess.TimeoutExpired):
                        child.wait(timeout=0.025)
            check()
            if any(len(output.get(name) or b"") > maximum for name, _, maximum in pipes):
                raise ValueError(f"{label} exceeded the conversion output limit. Split the PDF into smaller files.")
            if child.returncode == ISOLATION_ERROR:
                raise ValueError("The workspace could not create a bounded PDF converter process on this host.")
            if child.returncode == MEMORY_EXCEEDED:
                raise ValueError(f"{label} exceeded the converter memory limit. Split the PDF into smaller files.")
            if child.returncode or output.get("data") is None or output.get("diagnostics") is None:
                raise ValueError(f"{label} could not finish. Check that the PDF is readable, unencrypted and within the conversion limits.")
            return output["data"], bool(output["diagnostics"].strip())
        finally:
            if child.poll() is None or any(reader.is_alive() for reader in readers):
                with suppress(ProcessLookupError):
                    if os.name == "nt":
                        child.kill()
                    else:
                        os.killpg(child.pid, signal.SIGKILL)
            for reader in readers:
                reader.join()
