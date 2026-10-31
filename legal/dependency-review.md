# Dependency and data-rights review

Reviewed on 2026-10-31 using the exact Python pins in `requirements/`, installed
wheel license files, metadata, and upstream references. This is an evidence inventory,
not a legal clearance or permission to ship a paid service. The current project remains MIT-licensed and is not being sold commercially.

## Conditions relevant to this project and any future commercial use

| Component | Installed evidence | Required resolution |
| --- | --- | --- |
| VectorBT 1.0.0 | Apache-2.0 with Commons Clause. The additional condition restricts selling specified products or services whose value derives substantially from its functionality. | Obtain appropriate written commercial permission or replace the dependency before a paid product relying on that functionality is released. |
| yfinance 1.7.0 / Yahoo data | Library code is Apache-2.0; upstream describes Yahoo's finance API as intended for personal use. Software licensing does not grant data redistribution rights. | Establish provider rights for the intended paid use, display and redistribution, or integrate a suitably licensed provider. |
| Exchanges, issuer reports and feeds | Each source has separate access and reuse terms. Automated exchange fetching remains opt-in. | Confirm permissions for ingestion, storage, display and redistribution for the actual product. |

Primary references: [VectorBT license](https://github.com/polakowo/vectorbt/blob/master/LICENSE.md),
[yfinance upstream notice](https://github.com/ranaroussi/yfinance).
The retained exact installed license files are the version-specific evidence;
upstream default branches may change.

## Component obligations

Most top-level software packages use MIT, BSD or Apache terms. Preserve required
license, copyright and attribution notices when distributing them. This does not
mean every transitive dependency or bundled native library is permissively licensed.

- `psycopg2-binary` uses LGPL with an exception; inspect the actual distribution
  and bundled libraries when delivering a binary or container.
- `pikepdf` and `certifi` include MPL obligations. Preserve their terms and assess
  source obligations for modifications and distribution of covered files.
- NumPy and SciPy wheels include native-library notices, including GPL/LGPL text
  and runtime exceptions in some builds. Do not treat the package's headline BSD
  license as an exhaustive license list for every bundled binary.
- `pypdfium2` includes dependency licenses in addition to its own notices. Inspect
  all notices in the specific platform artifact.
- Chrome/Chromium used for chart rendering, Tesseract used for OCR, system packages,
  model services and any future frontend dependencies require their own review.

## Inventory scope and gaps

[dependency-inventory.json](dependency-inventory.json) covers all 151 unique exact
package/version pins found across the current requirements profiles. Installed
artifacts provide retained notices for 146. Two pins (`pywin32` and `watchdog`)
were not installed at the pinned version in the review environment. Three installed
packages did not ship separate notice files detected by this inventory and require
further license evidence. Every row retains an explicit review status; none is
marked commercially cleared. Missing notice files affect `openai-codex`,
`openai-codex-cli-bin` and `streamlit`; metadata alone is not a substitute for full license notices.

Full retained notice texts are under `third-party/`; their SHA-256 hashes and
source project URLs are recorded in the inventory. License text extraction is
heuristic and needs human review, especially for multi-license bundles and exceptions.
The inventory does not resolve unlocked research-only transitive dependencies,
optional extras absent from this environment, platform-specific wheels or data rights.
Re-run it against each proposed release installation and resolve every gap before
customer distribution. These records do not replace the notices shipped by upstream.
