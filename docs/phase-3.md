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

Start an empty local manager with `python -m kbforge --collections`, or open **Collections** in a local workspace launched against an existing collection. Create or open a folder by its full path on the host. Each workspace shows the collection name and path, and the footer links to the GitHub project and displays the release version.

Under **Settings**, preview and confirm identity, future ID format, and scheduled backup settings. Existing articles and ID reservations retain their original IDs. Expand **Advanced settings** to edit languages, document types and required headings, typed custom metadata, the suggested review interval, publication policy and destinations, or workspace branding. The review interval suggests a date for new drafts and newly recorded reviews. A preview lists affected settings and new article validation findings. Resolve blocking errors, such as removing a language that existing editions use, before applying. The canonical configuration remains `kbforge.yaml`. See the [Documentation Standard](standard.md) for keys and examples.

Under **Backups**, choose an existing directory outside all collections to create an integrity-checked ZIP. To restore, give the full path to a backup of one collection, preview it, and confirm a new folder. Review backup and publication destinations when using a restored collection. Use the Publication manager for site rollback.

### Update a supervised local workspace

Start the launcher from a clean Git checkout that already includes it. Stable update discovery uses the branch’s configured Git upstream. Use the same Python environment and collection arguments you normally use.

```sh
python -m kbforge --supervised --collections --port 8765
python -m kbforge --supervised ../fictional-collection --port 8765
```

In PowerShell, use `py -3.13` in place of `python` when that is how you launch KB Forge. Choose one command. Keep the launcher running in its terminal. Existing deployments can move to this launcher after a normal, manual upgrade.

1. Save work in each open workspace. Finish or cancel staged imports. Back up your collections before a release that changes the collection standard.
2. Select **Updates**, check for a newer stable release, and review compatibility notes. Confirm the installation. A detected dirty editor or staged import holds the update. The confirmation also covers unsaved work the launcher cannot detect, such as a suspended browser or another process.
3. The launcher keeps the previously installed code and checks each original address against the expected version and collection. The requesting browser tab returns to the page it came from when those checks pass. Open editor or confirmation forms from before the restart must be reloaded. Editor recovery is available at the original workspace address.

If the new version fails the checks, the launcher tries to start and verify the previous version. If a tab cannot reconnect, inspect the launcher's terminal before reloading. To deliberately return to the previous supervised installation, stop the launcher and rerun the same command with `--supervised-rollback` in place of `--supervised`. Code rollback leaves collection files as they are. Use a verified backup restored to a separate folder if you also need to recover collection content.

Updates with dependency changes require manual preparation. Ordinary CLI launches, explicit LAN workspaces, Windows Task Scheduler, and externally managed services use their existing start and restart commands. Keep the original collection path, port, address, and environment for those launches. Release candidates use separate checkouts and are excluded from stable update selection.

### Verification and assisted acceptance

Browser tests cover switching, settings, backup, restore, stale forms, and browser reconnection. For a single assisted session, use the [Milestone A acceptance guide](acceptance-v0.18-rc1.md). The optional runner keeps its HTTP UI and evidence export separate from KB Forge-specific test selection and fixture preparation in `tests/run_acceptance.py`.

The Intel macOS verification of the first Milestone A commit timed out in the PDF-enabled publication preflight and the Mermaid/SVG split preview. Standalone rendering and browser reconnection passed. The hosted matrix now runs acceptance even when regression tests fail. Trusted branch runs retain the structured reports and timing diagnostics for seven days. The diagnostics distinguish Chrome startup, the browser response, publication validation and export, PDF font and layout work, and the separate diagram renderer. They omit request contents, session values, collection paths, and raw browser logs.

The next Intel macOS run passed both checks. Cold PDF-enabled preflight took 108.3 seconds, including 105.6 seconds registering two variable font faces. Warm preflight took 2.4 seconds. The cold registration cost is a known optimization opportunity. Track cold and warm timings separately and preserve bilingual font coverage and PDF fidelity when evaluating changes.

## Future milestones

### Milestone B · Document migration and discovery

- **DOCX and PDF import.** Use controlled Pandoc conversion for Word and evaluate local PDF text extraction before optional offline OCR for scanned pages. Cover English and Simplified Chinese. Report page-level conversion problems such as uncertain reading order, weak OCR confidence, and elements requiring manual reconstruction. Preserve provenance so reviewers can locate the original document and page.
- **Bulk migration.** Stage batches from approved local sources, with progress, duplicate detection, and resumable review. Keep per-document conversion results and diagnostics so a single failure can be retried without repeating a batch. Let reviewers inspect and correct Markdown, metadata, document type, and assets before confirming a new draft or an update.
- **Import safeguards.** Reuse the existing validation, ID reservations, stale-preview detection, revision snapshots, and explicit confirmation. Maintain a clear boundary between draft imports and publication. Keep source documents, OCR intermediates, and diagnostic output local, and use synthetic fixtures for testing.
- **Knowledge discovery.** Improve authoring and published search separately, using only published fields in reader indexes.

Milestone B starts after Milestone A acceptance and separate authorization.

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
