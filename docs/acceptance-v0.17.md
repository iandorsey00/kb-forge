# KB Forge v0.17.0-rc.1 acceptance

Run this checklist independently on Windows and Linux. The test collection comes from the stable v0.16.0 tag. Use a fresh test parent directory and a free loopback port. The example data and publication destination stay outside the checkout.

## 1. Set up the test checkout

Install Git, Python 3.11 or later, and Pandoc. For branded PDF or diagram checks, follow the [offline rendering setup](standard.md#install-offline-rendering-support). From the test parent directory, run the commands for your platform.

### Windows PowerShell

```powershell
git clone https://github.com/iandorsey00/kb-forge.git kb-forge-phase2
Set-Location kb-forge-phase2
git fetch origin tag v0.17.0-rc.1
git switch --detach v0.17.0-rc.1
git archive --format=zip --output=../kbforge-v016-example.zip v0.16.0 example
Expand-Archive -LiteralPath ..\kbforge-v016-example.zip -DestinationPath ..\kbforge-phase2-data
py -3.13 -m venv ..\kbforge-phase2-venv
$python = '..\kbforge-phase2-venv\Scripts\python.exe'
& $python -m pip install -r requirements-import.txt -r requirements-pdf.txt
```

### Linux shell

```sh
git clone https://github.com/iandorsey00/kb-forge.git kb-forge-phase2
cd kb-forge-phase2
git fetch origin tag v0.17.0-rc.1
git switch --detach v0.17.0-rc.1
git archive --format=zip --output=../kbforge-v016-example.zip v0.16.0 example
python3 -m venv ../kbforge-phase2-venv
python=../kbforge-phase2-venv/bin/python
"$python" -m zipfile -e ../kbforge-v016-example.zip ../kbforge-phase2-data
"$python" -m pip install -r requirements-import.txt -r requirements-pdf.txt
```

Add the following two top-level fields immediately after the opening brace of `../kbforge-phase2-data/example/kbforge.yaml`. Keep the existing configuration fields.

```json
  "publication_destinations": {"acceptance": "../published"},
  "publication_policy": {"overdue_reviews": "block"},
```

Start KB Forge with `& $python -m kbforge ..\kbforge-phase2-data\example --port 8776` on Windows or `"$python" -m kbforge ../kbforge-phase2-data/example --port 8776` on Linux. Open `http://127.0.0.1:8776/`. Use the same paths and port when restarting. In a separate terminal, confirm health with `Invoke-RestMethod http://127.0.0.1:8776/health` or `curl --fail http://127.0.0.1:8776/health`.

## 2. Dashboard and review

1. Open the **Published** and language counts and verify their filters. The stable example starts with three published article IDs and four published editions. The intentional draft findings appear in the dashboard and validation view. Click an owner and an overdue count to verify that each opens the appropriate filter.
2. Open the English edition of `FIELD-000001` and note its revision. Choose **Manage article → Record review**. Set a date 15 days ahead, choose **No content changes needed**, and save. Verify the revision is the same and **Due within 30 days** now includes that edition.
3. Edit the English edition and add a fictional sentence inside an existing section. Save with a revision note. Verify that the revision advances and **Outdated translations** shows the Simplified Chinese edition of the same article.

## 3. History and bulk editing

1. Open **Manage article → Revision history** on the English edition. Choose its pre-edit snapshot, compare the Markdown and metadata, and restore. Verify that the sentence is gone, the revision advanced again, the review record is still shown, and the Chinese edition remains unchanged.
2. In **Catalog**, select only the English editions of `FIELD-000001` and `FIELD-000002`. Choose **Edit selected metadata**, set **Owner** to `Fictional Workshop Team`, and preview. Verify both prior values and the scope. Confirm and check that the unselected Chinese edition and its owner are intact. Repeat the same edit and verify the preview reports zero changes.
3. Preview another bulk edit. Before confirming, save an ordinary edit to one of its selected editions in another tab. Confirming the old preview should refuse the operation. Check that the other selected edition was untouched and the intervening edit is intact.

## 4. Preflight, activation, and rollback

1. Open **Tools → Publication manager**. Choose **acceptance**, enable the API, optionally enable branded PDFs, and run preflight. The four published editions should be listed. Inspect the translation warning if the source revision advanced. Confirm the release and save its ID. Open `../kbforge-phase2-data/published/index.html` in a browser. In the active release directory, check `api/v1/catalog.json` and verify the draft `FIELD-000004` is absent.
2. Temporarily set the English `FIELD-000001` review date to `2000-01-01` in the editor and save. Run preflight again. The configured policy should block publication, and the active release ID and published site should remain the same.
3. Record a new review with a future date, then change the English title to `Fictional display troubleshooting guide`. Publish again after preflight. Confirm the new title appears in the new site.
4. Preview rollback to the first release and confirm. Check that the first site is active again while the workspace retains the new title and its latest revision.

## 5. Back up and restore a copy

Stop the test workspace before extracting the backup. The commands assume the original test checkout and interpreter variables above.

```powershell
& $python -m kbforge ..\kbforge-phase2-data\example --backup-collection --output ..\kbforge-phase2-backup.zip
& $python -m zipfile -e ..\kbforge-phase2-backup.zip ..\kbforge-phase2-restored
& $python -m kbforge ..\kbforge-phase2-restored\example --port 8777
```

```sh
"$python" -m kbforge ../kbforge-phase2-data/example --backup-collection --output ../kbforge-phase2-backup.zip
"$python" -m zipfile -e ../kbforge-phase2-backup.zip ../kbforge-phase2-restored
"$python" -m kbforge ../kbforge-phase2-restored/example --port 8777
```

Open `http://127.0.0.1:8777/`. Verify the restored title and review, both language editions, image display, one historical diff, and the ID registry. A collection ZIP contains the source collection. Keep a separate backup of the managed publication destination and its releases.

## 6. Restart and report

Automatic application restart and browser refresh are deferred. Save work, stop the test process, and run the same launch command. Confirm the collection opens, the health endpoint responds, and the previous article URL still works. Use the same service or scheduled task if testing a managed launch. In a detached release-candidate checkout, select app versions with Git.

Record the operating system, Python version, and the first failed step, if any. Mark subsequent steps pending until they are performed. Keep acceptance records and screenshots with real collection details outside the repository.
