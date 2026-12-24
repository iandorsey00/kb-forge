"""Verify collection-scoped inheritance with the real Windows Local Service token."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from uuid import uuid4

from kbforge.article_changes import install_article_files
from kbforge.backup import backup_collections
from kbforge.collection_restore import preview_restore, restore_collection
from kbforge.importing import Source, install_import
from kbforge.renumber import id_operation
from kbforge.repository import Repository, article_source, initialize_collection, write_json

SERVICE = "S-1-5-19"
CHECK = """
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSCommandPath
$Paths = Get-Content -LiteralPath (Join-Path $Root 'checks.json') -Raw | ConvertFrom-Json
$Results = foreach ($Path in $Paths) {
    try {
        if ([System.IO.Directory]::Exists($Path)) {
            (Get-ChildItem -LiteralPath $Path -ErrorAction Stop).Count | Out-Null
            'directory'
        } else {
            (Get-FileHash -LiteralPath $Path -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
        }
    } catch { 'unreadable' }
}
$Record = @{
    identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    results = @($Results)
}
$Temporary = Join-Path $Root 'receipts/check.tmp'
$Result = Join-Path $Root 'receipts/check.json'
$Record | ConvertTo-Json -Compress | Set-Content -LiteralPath $Temporary -Encoding UTF8
Move-Item -LiteralPath $Temporary -Destination $Result
"""


@unittest.skipUnless(sys.platform == "win32" and sys.version_info >= (3, 13),
                     "Requires Python 3.13+ on native Windows")
class WindowsCollectionAccessTest(unittest.TestCase):
    def run_command(self, *args):
        process = subprocess.run(args, capture_output=True, text=True, timeout=30)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        return process.stdout

    def service_read(self, paths):
        task = "KBForge-Fictional-Reader-" + uuid4().hex
        results = self.root / "receipts" / "check.json"
        results.unlink(missing_ok=True)
        write_json(self.root / "checks.json", list(map(str, paths)))
        executable = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"

        def quoted(value):
            return "'" + str(value).replace("'", "''") + "'"

        arguments = f'-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "{self.root / "check.ps1"}"'
        # Set the service-account logon type explicitly. The task has no time trigger.
        command = f"""
$ErrorActionPreference = 'Stop'
$Action = New-ScheduledTaskAction -Execute {quoted(executable)} -Argument {quoted(arguments)} -WorkingDirectory {quoted(self.root)}
$Principal = New-ScheduledTaskPrincipal -UserId '{SERVICE}' -LogonType ServiceAccount
Register-ScheduledTask -TaskName '{task}' -Action $Action -Principal $Principal | Out-Null
"""
        self.run_command(str(executable), "-NoProfile", "-NonInteractive", "-Command", command)
        try:
            self.run_command("schtasks.exe", "/Run", "/TN", task)
            deadline = monotonic() + 25
            while not results.is_file() and monotonic() < deadline:
                sleep(.1)
            if not results.is_file():
                status = self.run_command(str(executable), "-NoProfile", "-NonInteractive", "-Command",
                                          f"(Get-ScheduledTaskInfo -TaskName '{task}').LastTaskResult")
                self.fail(f"The native Local Service task did not return a receipt. Task result {status.strip()}.")
            record = json.loads(results.read_text(encoding="utf-8-sig"))
            self.assertEqual(record["identity"], SERVICE)
            return record["results"]
        finally:
            self.run_command("schtasks.exe", "/Delete", "/TN", task, "/F")

    def test_local_service_reads_import_update_rollback_and_restored_collection(self):
        from os import replace
        from test_source_catalog import vector_pdf

        # A service account may be denied access by a hosted interactive user's profile.
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="kbforge-acl-", dir=os.environ["ProgramData"])))
        self.run_command("icacls.exe", str(self.root), "/grant", "*" + SERVICE + ":(OI)(CI)(RX)")
        receipts = self.root / "receipts"
        receipts.mkdir()
        self.run_command("icacls.exe", str(receipts), "/grant", "*" + SERVICE + ":(OI)(CI)(M)")
        (self.root / "check.ps1").write_text(CHECK, encoding="utf-8")
        with TemporaryDirectory(dir=self.root, prefix="private-stage-") as private:
            original_problem = Path(private) / "moved.md"
            original_problem.write_text("Synthetic private stage", encoding="utf-8")
            moved = self.root / "moved.md"
            original_problem.rename(moved)
            self.assertEqual(self.service_read([moved]), ["unreadable"])
        moved.unlink()

        collection = self.root / "fictional"
        initialize_collection(collection, "Fictional Windows Collection", "WIN", 5, "en-US")
        repo = Repository(collection)
        config = repo.config
        config["templates"]["drawing"] = {"label": "Fictional drawing", "sections": [], "presentation": "original-pdf"}
        write_json(repo.path("kbforge.yaml"), config)
        repo = Repository(collection)
        image = vector_pdf()
        meta = {"title": "Fictional original", "owner": "Fictional owner", "type": "drawing",
                "language": "en-US", "original_pdf": "original.pdf"}
        install_import(repo, Source({"source.md": article_source(meta, "Original reference.").encode()},
                                    {"original.pdf": image}), confirmation=self.root / "receipts" / "import.json")
        live = repo.article_path("WIN-00001", "en-US")
        asset = live.parent / "assets" / "original.pdf"
        install_import(repo, Source({"source.md": article_source(meta, "Revised reference.").encode()},
                                    {"original.pdf": image}), mode="update", target="WIN-00001")
        snapshot, = repo.path("history", "imports", "WIN-00001").iterdir()
        paths = [live.parent, live, asset, snapshot / "en-US.md", snapshot / "assets" / "original.pdf",
                 snapshot / ".revision.json"]
        expected = ["directory", *[sha256(path.read_bytes()).hexdigest() for path in paths[1:]]]
        self.assertEqual(self.service_read(paths), expected)

        def interrupted(source, destination):
            if destination == asset:
                raise PermissionError("Injected failure after installing Markdown")
            return replace(source, destination)

        # Keep the actual undo of the Markdown write in the file transaction.
        with id_operation(repo), patch("kbforge.article_changes.os.replace", side_effect=interrupted):
            with self.assertRaisesRegex(PermissionError, "Injected"):
                install_article_files(repo, {live: b"Temporary content", asset: image})
        self.assertEqual(self.service_read(paths), expected)

        backup = self.root / "fictional.zip"
        backup_collections(collection, backup, record=False)
        restored = self.root / "restored"
        restore_collection(backup, restored, preview_restore(backup, restored).fingerprint)
        restored_paths = [restored / path.relative_to(collection) for path in paths]
        self.assertEqual(self.service_read(restored_paths), expected)
        self.assertEqual(asset.read_bytes(), restored_paths[2].read_bytes())
        self.assertFalse([finding for finding in Repository(restored).validate() if finding[0] == "Error"])
