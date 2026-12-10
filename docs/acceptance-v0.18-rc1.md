# Milestone A acceptance

English · [简体中文](acceptance-v0.18-rc1.zh-CN.md)

Use a separate checkout of the candidate. Run the command from that checkout with Git, Python 3.11 or later, and Pandoc available. Install the existing [PDF and browser verification dependencies](../README.md) and [offline diagram tools](standard.md#install-offline-rendering-support), or reuse the test environment from the previous release. The runner reports unavailable prerequisites. It creates fictional collections on loopback and puts evidence outside the source checkout.

Windows PowerShell

```powershell
$report = Join-Path $env:TEMP ('kb-forge-a-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
py -3.13 -B tests/run_acceptance.py --mode both --gui --output $report
```

macOS and Linux

```sh
report="$(mktemp -d)"
python3 -B tests/run_acceptance.py --mode both --gui --output "$report"
```

Open the runner address printed in the terminal. Keep the terminal open. Wait for the automated results and the assisted workspace to finish preparing. Report any failed or skipped mandatory check in the same ZIP.

Complete three short tasks. Focus your feedback on what you can find, what is clear, and where you hesitate. The automated checks inspect the saved files, verify rollback after a failed restart, and check that old forms cannot write after a restart.

1. **Switch between collections.** Open **Collections** in a second tab and select the other fictional collection there. Check that the title and location identify the collection in each tab. Try keeping an unsaved note in one tab while using the other. Check whether you can return to the original edit easily.
2. **Preview settings and recovery.** Expand **Advanced settings**, change the suggested review interval, and use **Preview settings**. See if you can tell what would change and how to apply it. Try **Backups**, then **Restore a backup to a new folder**. Use the runner’s prepared ZIP and a new folder next to that ZIP. Check that the before-and-after state is clear.
3. **Rehearse an update.** Select **Prepare update rehearsal**, then **Open in separate window**. Open **Updates**, check for a stable update, and confirm the fictional release. Check whether the progress, return to the original page, and installed version are easy to understand. The rehearsal uses a separate local Git repository and fictional releases.

Use the task footer to advance, and attach screenshots or comments only where they help explain your assessment. Select **Review results**, review the report for private information, and download the combined evidence ZIP. To resume, rerun the same command with the same output directory and checkout. Stop the runner with Ctrl+C when finished.
