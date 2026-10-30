# Optional PDF preprocessing

The filing workflow can attempt to repair or decrypt PDFs and produce OCR text for
review. These tools run locally and do not require a paid model. Install the optional
Python dependencies into the environment used by the application:

```sh
python -m pip install -r requirements_pdf.txt
```

OCR also requires a separately installed `tesseract` executable on `PATH` and its
English language data. Repair and decryption use pikepdf. Installation alone does
not guarantee that a damaged document can be repaired or that OCR will be accurate.

## Local CLI

For a damaged PDF, an image-only PDF, or a PDF for which you have an authorized
password, run the local tool with one or more operations:

```sh
python scripts/preprocess_pdf.py --input report.pdf --output-directory private-output --repair
python scripts/preprocess_pdf.py --input report.pdf --output-directory private-output-ocr --ocr --pages 1 3
python scripts/preprocess_pdf.py --input encrypted.pdf --output-directory private-output-decrypted --decrypt
```

`--decrypt` prompts for the password through `getpass`; it is not a command-line
argument. The CLI refuses an insecure echoed password prompt. Do not send the
password to an MCP tool: no MCP password argument is provided. Inspect the decrypted
PDF against the original before supplying it to a filing workflow.

The output directory must be private. The CLI creates it with mode `0700` if it
does not exist and creates files with mode `0600` and exclusive creation; it never
overwrites existing outputs. On success it retains `original.pdf`, a `derived.pdf`
when a rewrite was requested, `ocr-review.json` when OCR was requested, and
`manifest.json`. The manifest identifies the original and derived SHA-256 hashes,
page mapping, transformations, warnings, and OCR review-file hash as applicable.
Keep these files together privately. The local manifest is separate from MCP's
processing receipts: uploading only the locally decrypted PDF does not automatically
link that upload to the encrypted original.

OCR text is a **needs-review candidate**, not a financial fact. Compare it with the
original page, especially numbers, signs, periods, units, and reporting basis. It is
never automatically ingested as verified facts. A best-effort rewrite also requires
inspection: a successful save is not proof that the document is complete or faithful.

## MCP workflow

`preprocess_filing` accepts an issuer identifier and exactly one of a base64 PDF,
a reviewed official source URL, or an owned archive ID, plus `repair` and/or `ocr`.
The URL and archive options avoid putting the full document in model context. If OCR
is requested, use `pages` to select original one-based page numbers; at most 20 pages
can be selected. Without a selection, the entire document is OCR'd only if it has at
most 20 pages.

A successful request retains the original and any rewritten PDF in the owner-scoped
archive and returns a processing ID, archive IDs, SHA-256 hashes, page mapping, and
warnings. `get_preprocessed_filing` returns provenance and bounded OCR previews; use
its `page`, `offset`, and `limit` arguments to inspect more text. It does not return
PDF bytes. OCR-only processing does not produce an ingestible rewritten PDF.

After personally inspecting the retained original and rewritten PDF, call
`ingest_preprocessed_filing` with the processing ID, filing metadata, an `as_of`
time, and `reviewed=true`. This is the caller's assertion of review, not an
independent attestation. The service checks the retained original and derived hashes
and links them to the imported source. Extracted facts remain unverified. OCR
candidates do not enter that import; individually reviewed source facts must be
recorded explicitly through the appropriate fact-recording workflow.

## Limits and failure behavior

Preprocessing requires POSIX process controls. Linux applies a 768 MiB worker
address-space limit. On macOS, the parent samples the resident memory of the worker
process group, including OCR children, every 100 ms and terminates it above 768 MiB;
short peaks between samples can exceed that threshold. macOS environments that deny
process monitoring return `needs_action` rather than proceeding without it. Other
non-POSIX environments return `needs_action`.

Input and rewritten PDFs are limited to 40 MiB; source PDFs to 1,000 pages; OCR to
20 selected pages, 20 million pixels per page and 60 million pixels total; and OCR
text to one million characters. Processing has a 70-second wall limit, a 60-second
CPU limit for the worker, and a 45-second per-page Tesseract limit. When a dependency,
resource control, password, or supported source is unavailable, preprocessing
returns `needs_action`; it does not claim a successful repair or invent facts.

The same macOS resident-memory monitoring now covers financial PDF extraction,
including automatic page discovery. Workers use Python isolated mode; resource
controls are not an OS sandbox. Decoded content streams are preflighted before
native page discovery (8 MiB per page, 64 MiB per document), with bounded decoder
outputs. A small compressed file can therefore be refused before native expansion.

`QUANT_PDF_ENABLED=0` disables both extraction and repair/OCR; preprocessing refuses
before an official source download. The Render template sets this flag off because
the free instance is too small for concurrent native workers. The minimal filing
libraries are separately locked in `requirements_filing.lock`; desk and optional
repair dependencies have `requirements_desk.lock` and `requirements_pdf.lock`.
Install a locked profile with `pip install --require-hashes -r requirements_desk.lock`
(and optional `requirements_pdf.lock`). Extraction and preprocessing require the
documented POSIX resource controls; Windows clients can use a suitable remote MCP
backend, while the lean Windows suite covers deterministic non-native workflows.
