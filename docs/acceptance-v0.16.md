# KB Forge v0.16.0-rc.2 acceptance

Run this procedure independently on Windows and Linux. It uses a separate checkout, a fictional collection, and port 8776. Keep the production instance running separately. Back up any private collection before trying the candidate on a private test copy.

## 1. Launch the explicit candidate

Install Git, Python 3.11 or later, and Pandoc. Install optional PDF and diagram dependencies if testing those outputs. The [diagram guide](standard.md#install-offline-rendering-support) has platform instructions. Run the following in an empty test parent directory.

**Windows PowerShell**

```powershell
git clone https://github.com/iandorsey00/kb-forge.git kb-forge-rc
Set-Location kb-forge-rc
git fetch origin tag v0.16.0-rc.2
git switch --detach v0.16.0-rc.2
Copy-Item -Recurse .\example ..\kbforge-rc-collection
py -3.13 -m pip install -r requirements-import.txt -r requirements-pdf.txt
py -3.13 -m kbforge ..\kbforge-rc-collection --port 8776
```

**Linux**

```sh
git clone https://github.com/iandorsey00/kb-forge.git kb-forge-rc
cd kb-forge-rc
git fetch origin tag v0.16.0-rc.2
git switch --detach v0.16.0-rc.2
cp -R example ../kbforge-rc-collection
python3 -m venv ../kbforge-rc-venv
../kbforge-rc-venv/bin/python -m pip install -r requirements-import.txt -r requirements-pdf.txt
../kbforge-rc-venv/bin/python -m kbforge ../kbforge-rc-collection --port 8776
```

Open `http://127.0.0.1:8776/`. In a second terminal, run `Invoke-RestMethod http://127.0.0.1:8776/health` on Windows or `curl --fail http://127.0.0.1:8776/health` on Linux. Use the same path and port when restarting. On a dedicated LAN test instance, use the selected LAN address and keep its original bind argument.

## 2. Import and revise a fictional article

1. Download the English and Simplified Chinese authoring specifications. Confirm that they show the candidate collection’s templates and `$next_number`, and contain a fictional example.
2. Save the synthetic Markdown example below outside both checkouts. Choose **Import article**. Verify that the preview proposes `FIELD-000005`. Cancel, open the same source again, and check that the same ID is offered. Confirm and verify Draft, Revision 1.
3. Upload that file again. Verify the duplicate notice and check that an independent import requires the additional confirmation. Cancel it.
4. Change a line in the file and upload it. Choose **Update an existing article**, select the imported ID, and refresh the preview. Before confirming, open the saved article in another tab and save a different change. The original import confirmation should report that the saved article changed. Verify the newer editor text is intact.
5. Refresh the import preview, review the changes, and confirm. Verify the same ID, the next revision, and the prior saved content under `history/imports/<ID>/`. Repeating an unchanged update should leave the revision and snapshot count alone.
6. Change `type` to an unknown value in a copy. Preview the import, select a collection type, and verify that missing template headings are reported until the Markdown is corrected.

```markdown
---
{
  "id": "$next_number",
  "language": "en-US",
  "title": "Read the fictional bench indicator",
  "owner": "Documentation team",
  "type": "procedure",
  "review_on": "2099-12-01"
}
---

## Purpose

Verify the state of a fictional test bench.

## Steps

Record the indicator state.
```

### RC2 workspace checks

1. In the preview, switch among **Import as new**, **Update existing**, and **Preserve ID for migration**. Verify that the relevant field is the only one shown. Changing a field should disable confirmation until **Refresh preview** is selected.
2. Reopen a package with a matching article ID. Use the recommended update action. Review the original and proposed revisions and open **Markdown changes**. In new mode, verify that the separate-copy authorization appears only for duplicate findings.
3. Use Tab and Space to select confirmation options. Clicking a checkbox label should toggle only that control. Verify that **Move to trash** and **Permanently delete** are visually separate from other actions.
4. Change the catalog query, language, status, sorting, grouping and view. Open an article, return, restart KB Forge, and reopen the catalog. Verify that an explicit URL value takes precedence and **Reset filters and view** restores collection defaults. Try a second collection on the same port to confirm isolation.

## 3. Recover and render

1. On the test article, use **Manage article → Move to trash**. Verify the confirmation summary and removal from the catalog. Restore it and verify its content and ID. Trash it again and confirm permanent deletion, then verify that the next import offers a different ID.
2. Open **Diagram diagnostics** and run the offline checks. Copy `tests/fixtures/diagrams/cabinet.svg` into a test article through **Images**, and insert a Mermaid diagram with the editor button. Verify Split, Preview, the saved article and a branded PDF. Reopen the Markdown package and confirm that it contains the original Mermaid fence and SVG.
3. Back up the disposable collection and restore it to a new directory. Verify the restored edition, snapshots, and any remaining trash entries. A managed publication retains already-published files until a successful new publication.

## 4. Check update safety and restart

1. Open **Updates** in the candidate. The detached candidate checkout should direct you to Git for updates. Candidate tags are installed explicitly.
2. In a separate `main` checkout initialized at v0.15.0, confirm that **Updates** does not offer the candidate. The candidate lives outside the stable branch. To exercise the revised updater with a synthetic Git remote, run `python -m unittest discover -s tests -p test_update.py` from the candidate (use `py -3.13` or the virtual environment’s interpreter as appropriate).
3. Confirm any open editor changes are saved. Stop the candidate with Ctrl+C or the same service or scheduled task used to launch it. Restart with the same launch command and environment. Confirm that the same collection and port open, `GET /health` succeeds, and the previous article URL can be reopened.
4. Automatic restart and browser refresh are deferred in this candidate. If the restart fails, check console or service logs, the configured port, Pandoc and the optional dependency paths. Recover by launching the unchanged stable checkout against a verified backup or disposable collection copy.

Record the OS, Python version, and the first failed step, if any. Keep article contents, screenshots, bind addresses, and local paths in a private acceptance record.
