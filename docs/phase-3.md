# Phase 3 development

Start from v0.17.0. Each milestone has its own acceptance and release decision. Use fictional collections and keep production and personal files outside the repository.

## Milestone A · Collection management and operations

| Increment | Reuse | Acceptance |
| --- | --- | --- |
| Open and create collections | Repository loading, the existing initializer, loopback listener, form token, and editor recovery | Two browser tabs can edit separate collections. A form from one collection cannot write to another. Restart preserves the recent list. The anonymous LAN workspace does not offer host file operations. |
| Settings and recovery | Canonical `kbforge.yaml`, identifier validation, the collection write lock, and the existing ZIP backup | Preview does not write. A changed config invalidates an old form. Existing files and reserved IDs survive changes to numbering. A backup can be inspected and restored to a new folder. Unsafe, changed, or damaged archives leave the destination unmodified. |
| Additional settings | Existing template, metadata, palette, publication policy, and destination validators | Document the effects of editing languages, templates, publication governance, and output paths. Preview validation differences before applying settings that affect existing articles. |
| App update and restart | Stable Git updater, explicit confirmation, write coordination, and `/health` | Preserve rollback information. Drain in-flight writes before changing processes. Prove the relaunched process is running the expected code and serving the expected collection before reconnecting. Verify on Windows, macOS, and Linux. Externally managed instances use their configured service manager and manual recovery instructions. |

One local process gives each collection its own loopback address and form token. Opening another collection preserves existing tabs and their drafts. A supervised update keeps each open collection at the same address. If you stop and start the launcher yourself, reopen secondary collections from the recent list. That list is per operating-system user and stays outside the source checkout.

### Use the collection manager

Run `python -m kbforge` to reopen the last accessible local collection. Use `--collections` to open the manager explicitly, or select **Settings → Open or create another collection** from an open workspace. Create or open a collection by its path on the host. The collection name in the navigation and browser title identifies the workspace. **Settings** shows the full path under **Collection folder on the host**.

Use **Settings → Edit collection settings** to update the collection name or suggested review interval. ID and schedule controls expand separately. **Advanced settings** groups languages, document types, custom fields, publication checks and destinations, and appearance. The preview shows previous and proposed values, explains the effect, and identifies new validation findings. Existing article IDs and reservations stay in place. The canonical configuration remains `kbforge.yaml`. See the [Documentation Standard](standard.md) for keys and examples.

Under **Settings**, open **Backups and recovery** to create a verified backup or start restoration. Browse for a backup ZIP and choose its destination parent folder on the host. Enter a new folder name or use the default based on the archived folder. Preview the resulting path before confirming. The browser lists host files for local deployments. If a ZIP is on a different computer, copy it to the host first. Anonymous LAN workspaces leave host file operations to the host operator. Review backup and publication settings before using a restored copy.

### Update a supervised local workspace

Start the launcher from a clean Git checkout that already includes it. Stable update discovery uses the branch’s configured Git upstream. Use the same Python environment and collection arguments you normally use.

```sh
python -m kbforge --supervised --collections --port 8765
python -m kbforge --supervised ../fictional-collection --port 8765
```

In PowerShell, use `py -3.13` in place of `python` when that is how you launch KB Forge. Choose one command. Keep the launcher running in its terminal. Existing deployments can move to this launcher after a normal, manual upgrade.

1. Save work in each open workspace. Finish or cancel staged imports. Back up your collections before a release that changes the collection standard.
2. Select **Settings → Updates**, check for a newer stable release, and review compatibility notes. Confirm the installation. A detected dirty editor or staged import holds the update. The confirmation also covers unsaved work the launcher cannot detect, such as a suspended browser or another process.
3. The launcher keeps the previously installed code and checks each original address against the expected version and collection. The requesting browser tab returns to the catalog after a check started from Settings. Open editor or confirmation forms from before the restart must be reloaded. Editor recovery is available at the original workspace address.

If the new version fails the checks, the launcher tries to start and verify the previous version. If a tab cannot reconnect, inspect the launcher's terminal before reloading. To deliberately return to the previous supervised installation, stop the launcher and rerun the same command with `--supervised-rollback` in place of `--supervised`. Code rollback leaves collection files as they are. Use a verified backup restored to a separate folder if you also need to recover collection content.

Updates with dependency changes require manual preparation. Ordinary CLI launches, explicit LAN workspaces, Windows Task Scheduler, and externally managed services use their existing start and restart commands. Keep the original collection path, port, address, and environment for those launches. Release candidates use separate checkouts and are excluded from stable update selection.

### Verification and assisted acceptance

Browser tests cover switching, settings, backup, restore, stale forms, and browser reconnection. For a single assisted session, use the [Milestone A acceptance guide](acceptance-v0.18-rc2.md). The optional runner keeps its HTTP UI and evidence export separate from KB Forge-specific test selection and fixture preparation in `tests/run_acceptance.py`.

Windows acceptance of RC2 (`210723d`) passed 50 of 50 automated checks and 3 of 3 assisted checks. The reported result was `acceptance_complete: true`, with evidence ZIP integrity and candidate identity verified.

Two usability ideas remain open for the audit. Evaluate placing **Settings** next to **Catalog**. Investigate native file selection for locally hosted workspaces while keeping client-local files distinct from server-side paths in remote deployments. Neither item requires another release candidate on its own.

The Intel macOS verification of the first Milestone A commit timed out in the PDF-enabled publication preflight and the Mermaid/SVG split preview. Standalone rendering and browser reconnection passed. The hosted matrix now runs acceptance even when regression tests fail. Trusted branch runs retain the structured reports and timing diagnostics for seven days. The diagnostics distinguish Chrome startup, the browser response, publication validation and export, PDF font and layout work, and the separate diagram renderer. They omit request contents, session values, collection paths, and raw browser logs.

The next Intel macOS run passed both checks. Cold PDF-enabled preflight took 108.3 seconds, including 105.6 seconds registering two variable font faces. Warm preflight took 2.4 seconds. The cold registration cost is a known optimization opportunity. Track cold and warm timings separately and preserve bilingual font coverage and PDF fidelity when evaluating changes.

### Pre-stable unsaved-work check

The RC2 check used disposable collections with Chromium on Linux. An active editor in a separate browser profile held a supervised update. After suspending the editors until their activity leases expired, the update tab reconnected and the open editors kept their unsaved Markdown and titles. Reloading each editor at the original address exposed its own browser's recovery copy. An ordinary workspace allowed the update while other editors were active. A manual restart at the same address preserved checkpointed edits in both profiles. Recovery filled the editor without writing the article.

A simulated browser storage quota failure left the newest edits only in the open tab. After restart, the server rejected that tab's old form and told the user to reload. Reloading lost the edits that had no recovery copy. When a newer revision had been saved, the server rejected a stale save and the reopened editor offered the older recovery copy for review only.

RC3 adds **Download recovery copy** for editors that cannot store a draft or whose form or base revision is stale. It exports the live Markdown and edited fields locally without form tokens. Authors can open the latest editor separately and reconcile changes before saving. Browser recovery remains specific to the browser profile and workspace address, and an uncheckpointed draft cannot be recovered after the browser discards the tab. See the [focused RC3 verification guide](acceptance-v0.18-rc3.md).

### Performance, interface complexity, and operational friction audit

Complete Milestone A acceptance before this audit and finish the audit before expanding document migration. Optimize ordinary use around one collection. Keep frequent tasks in primary navigation and put specialized operations near the work they affect. Make advanced controls discoverable on demand and keep specialized dependencies optional. Remove avoidable steps before restyling a workflow. Prefer reusable code and existing processes over new dependencies, architecture, or background services.

Measure the steps and keyboard interactions required for the three assisted tasks. Record where users need to identify a collection, paste paths, switch contexts, wait, or retry. Separately track catalog response, editor preview, and cold and warm publication preflight. Compare those measurements with CI queue time, provisioning, each suite, evidence handling, and retries. Keep the comprehensive release matrix and use targeted checks during development.

In the two local Windows acceptance sessions, the automated portion took 155.75 seconds in RC1 (48 checks) and 285.55 seconds in RC2 (50 checks). Repeat comparable runs and inspect per-check timings, including browser startup, update rehearsal, and cold versus warm rendering. Two individual measurements cannot establish a general performance regression.

| RC1 hosted verification | Dependency step | Full regression | Automated acceptance |
| --- | ---: | ---: | ---: |
| Windows 2022 | 42 s | 231.7 s | 144.0 s |
| Intel macOS | 48 s | 418.7 s | 241.9 s |

The successful RC1 matrix took about seven minutes on Windows and twelve on Intel macOS. An earlier Intel attempt was cancelled after about 6m 43s in provisioning while Homebrew prepared Pandoc dependencies. A subsequent Intel attempt spent about 9m 36s on regression with a PDF preflight timeout, then about 5m 24s on passing acceptance. These runs explain how provisioning, cold rendering, and retries can compound. The observed jobs do not establish a single 30–45 minute application runtime. Retain the prebuilt Pandoc setup and compare first-attempt and cumulative timings in the audit. [Successful RC1 run](https://github.com/iandorsey00/kb-forge/actions/runs/48892170309) · [Provisioning attempt](https://github.com/iandorsey00/kb-forge/actions/runs/48882998090) · [Preflight timeout attempt](https://github.com/iandorsey00/kb-forge/actions/runs/48890756603)

## Future milestones

### Milestone B · Document migration

KB Forge v0.19.0 focuses on bulk DOCX and PDF migration. Search improvements follow in a later version, with separate work on workspace and published search. Published indexes use only published fields. Milestones C and D remain follow-up work.

- **DOCX and PDF import.** Use controlled Pandoc conversion for Word and evaluate local PDF text extraction before optional offline OCR for scanned pages. Cover English and Simplified Chinese. Report page-level conversion problems such as uncertain reading order, weak OCR confidence, and elements requiring manual reconstruction. Preserve provenance so reviewers can locate the original document and page.
- **Bulk migration.** Stage batches from approved local sources, with progress, duplicate detection, and resumable review. Keep per-document conversion results and diagnostics so a single failure can be retried without repeating a batch. Let reviewers inspect and correct Markdown, metadata, document type, and assets before confirming a new draft or an update.
- **Import safeguards.** Reuse the existing validation, ID reservations, stale-preview detection, revision snapshots, and explicit confirmation. Maintain a clear boundary between draft imports and publication. Keep source documents, OCR intermediates, and diagnostic output local, and use synthetic fixtures for testing.

### Milestone C · Localization and installation

Add shared interface translations, setup diagnostics, and first-run launch paths. Keep interface language separate from article language. Evaluate distribution options after confirming which dependencies are required in ordinary authoring and which are optional.

### Milestone D · Optional identity and shared editing

- **Optional Microsoft Entra ID sign-in.** Evaluate OpenID Connect for managed deployments and make it an explicit deployment choice. Keep standalone reading, authoring, validation, publishing, and backups available offline without an identity provider. A managed deployment must preserve its sign-in requirements during an identity-provider outage.
- **Role-based authorization.** Enforce collection-level permissions on the server for readers, editors, publishers, and administrators. Validate direct requests as well as the workspace UI, with clear handling of access removal and service operations.
- **Attribution and audit.** Record a stable actor identifier, timestamp, collection, operation, and outcome for material changes and privileged actions. Restrict access to audit records, protect them from unauthorized changes, define retention, and omit tokens and article bodies. Preserve portable Markdown, revision history, and the distinction between a person and an automated operation.
- **Concurrent editing.** Build on revision checks and recovery snapshots. Detect conflicting saves, previews, and metadata or asset changes. Preserve unsaved work and provide a way to compare or recover changes before retrying. Verify that simultaneous writers cannot silently overwrite work or leave partial updates.
- **Deployment privacy.** Store tenant identifiers, role mappings, redirect URLs, credentials, and audit records in deployment-controlled locations outside the public repository. Use fictional identities and synthetic collections in fixtures and examples.

Milestone D requires separate authorization. Its acceptance should cover offline standalone operation, role boundaries, attributable and auditable changes, and two-editor conflict recovery.

Evaluate production readiness separately after those milestones. Include installation and upgrades, rollback, indexing performance, offline use, accessibility, English and Simplified Chinese, and dependency and license review.
