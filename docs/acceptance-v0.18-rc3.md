# KB Forge v0.18.0-rc.3 verification

English · [简体中文](acceptance-v0.18-rc3.zh-CN.md)

RC3 addresses unsaved-work recovery. Carry forward the three assisted Windows passes from RC2 (`210723d`) for navigation and collection identification, settings and restoration, and supervised update restart and reconnection. The original Windows evidence stays with its RC2 candidate identity. The automated matrix runs against RC3, including two new recovery checks. Use a fresh automated report, and interpret any pending assisted entries separately from the unchanged RC2 outcomes.

## Focused safety check

Use only a fictional collection. The [automated browser tests](../tests/test_browser.py) exercise both failure conditions and verify the actual local download and the saved article. For an additional focused browser check, have the workspace reject an old editor form after a fixture restart or a newer save. Leave the old editor open when you attempt **Save changes**.

1. Choose **Download recovery copy** before reloading. Open the text file and verify that it contains the live Markdown, edited fields, and the article and revision you started from. The file is for manual recovery and may contain private article text.
2. Choose **Open latest editor in a new tab**. Compare the saved article with the recovery file. Copy only the edits you intend to keep, and save them explicitly from the new editor after reviewing any intervening revision.

## Comprehensive automated checks

Run the full regression suite and automated acceptance with the existing browser, Pandoc, Python, and diagram dependencies. Use a fresh evidence directory outside the checkout. These commands run automation alone.

```sh
python -B -m unittest discover -s tests -v
python -B tests/run_acceptance.py --mode auto --output "$(mktemp -d)"
```

On Windows, run the same commands with the established test Python and a fresh directory under `$env:TEMP` for the second command. The hosted matrix covers Windows, Intel and Apple silicon macOS, and Ubuntu on Python 3.11 and 3.13.
