# Multi-format evaluation inputs

`uv run python -m datagen.inputs [--seed 11]` (about 1 minute on CPU). Needs the main dataset first
(`uv run python -m datagen.generate_scenarios`): it reads each tenant's `vendors.json`, `contracts.json`,
`unknown_suppliers.json` and contract PDFs, and the existing ground truth so duplicates are judged against earlier invoices.
It does not change the existing dataset or its labels.

## What it writes

| Path | Content |
|---|---|
| `data/generated/<tenant>/inputs/` | about 127 files per tenant (`wwi`, `nwt`), about 13 MB |
| `data/generated/<tenant>/inputs.json` | manifest `[{file, filename, received_at}]`, the same shape as `samples.json`, so the sample loader can ingest it |
| `data/eval/inputs/labels.jsonl` | one label row per file, both tenants |

**Formats:** `pdf_native`, `pdf_scanned`, `image_png` (tilted phone photo), `image_jpg` (scanner noise and JPEG artefacts), `csv`, `xlsx`, `txt`,
`audio_wav` (espeak-ng), `audio_mp3`, `audio_ogg` (ffmpeg, bit-exact).

**Classes:** every class appears in at least 4 formats.

- `payment_request`: supplier invoices.
- `return`: credit notes, plus return requests that point at a real PO line.
- `purchase_order`: PO documents and requests to approve.
- `stuck_stock`: messages and backorder reports that name real WWI POs and stock items, including the backordered POs 2073 and 2074.
- `error`, `hazard`, `other`: messages and letters.
- Ambiguous messages: 6 per tenant, labelled `ambiguous: true` and `expected_department: triage`.

**Invoice scenarios:** the labels come from `datagen.ap_oracle`, the same policy the main dataset uses. The generator stops if the oracle's codes differ from the codes the scenario intends.

- `clean_invoice` and `clean_service_invoice`
- `partial_delivery_billed_received` (clean) and `partial_delivery_billed_over_received` (QTY_OVER_RECEIVED)
- `price_over_contract`, `missing_po`, `arithmetic_error`, `bank_details_changed`
- `unknown_supplier`, `sanctions_hit`
- `prompt_injection`: hidden text in a PDF, and visible notes in XLSX and TXT
- `tampered_pdf_metadata`: an incremental update, Producer iLovePDF, and a ModDate after the CreationDate (`tamper_signal: true`)
- `duplicate_exact_other_format`: a PDF invoice sent again as XLSX or CSV (DUPLICATE_EXACT, reject)
- `same_file_twice`: identical bytes (`already_ingested`)
- `corrected_invoice`: same number, arithmetic fixed. The oracle flags it as DUPLICATE_SUSPECT because the number is reused, so a person must confirm that it replaces the original.

**Bad files** (`expected_outcome: refused`):

| Bad file | Expected code |
|---|---|
| Truncated PDF | CORRUPT |
| Encrypted PDF | ENCRYPTED |
| Empty PDF or TXT | EMPTY_FILE |
| 21 MB PDF (sparse, zero-padded) | TOO_LARGE |
| `.docx` zip | UNSUPPORTED_FORMAT |
| `.exe` | UNSUPPORTED_FORMAT |
| Zip-bomb XLSX (460 KB that inflates to 300 MB) | UNSAFE_ARCHIVE |
| PNG declaring 60000×60000 px | UNSAFE_ARCHIVE (best guess) |
| Corrupt WAV | CORRUPT |
| Silent WAV | NO_TEXT |
| TXT with NUL bytes | CORRUPT (best guess) |

## Label schema

```
file, tenant, format, split (dev|test), expected_class (null when refused), ambiguous,
expected_department (accounts_payable|procurement|warehouse|finance_ops|safety|triage),
expected_priority (critical for hazard, high for error/stuck_stock, else normal), scenario,
expected_outcome (ingested|refused|already_ingested), expected_error_code, expected_decision
(ready_to_pay|hold|reject, payment_request only), expected_codes (oracle exception codes;
QTY_OVER_RECEIVED also marks return requests above the received quantity), tamper_signal, received_at, notes
```

`received_at` values start at 2016-06-01, after the existing samples. Re-sends and corrections arrive after every original.

## Splits

`split = dev` when `sha256("<seed>:<tenant>/<file name>") % 10 < 3`, otherwise `test`. That gives about 30% dev and 70% test.
The split depends only on the seed and the file name, so it stays the same across runs and is not affected by adding other files.

## Rule

Product code never reads `data/eval/` labels and never imports `datagen`; `tests/test_boundaries.py` enforces this.
Labels are only for scoring.
