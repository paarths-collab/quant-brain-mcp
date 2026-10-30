# Open-source licensing decision

Quant Brain retains its existing [MIT license](../LICENSE). The project is being
prepared for an open-source release and is not being sold commercially at present.
The repository stays private during preparation; that visibility setting does not
change the permissions granted by MIT to copies already received.

## Options considered

| Terms | Reuse and source implications |
| --- | --- |
| MIT / BSD | Broad reuse, modification and redistribution rights with notice requirements. MIT remains the selected project license. |
| Apache-2.0 | Permissive reuse with notice obligations and an express patent grant. |
| GPL / AGPL | Permit commercial use and require source availability under specified distribution or network-use circumstances. |
| MPL / LGPL | Component-level obligations can apply when distributing covered files or libraries. |
| Source-available restrictions | May restrict specified uses; do not assume every such license is open source. VectorBT's additional condition needs separate attention. |
| Proprietary terms | Do not match the current open-source decision and have not been applied. |

Sources: [GitHub's license comparison](https://choosealicense.com/licenses/) and
[default copyright permissions](https://choosealicense.com/no-permission/).
This compares relevant license families, not every available license.

MIT permits recipients to reuse and sell copies subject to its conditions. Keeping
the engine open source under MIT does not prohibit that reuse. Earlier MIT grants
remain intact. Contributor and third-party rights remain with their respective
holders; the root license does not override another component's terms.

## Dependency and data evidence

Read [the dependency review](dependency-review.md). The source project's MIT license
does not make every dependency MIT-licensed or grant rights to redistribute market
data. VectorBT includes a Commons Clause condition; yfinance's upstream notice
separately describes personal-use restrictions for the Yahoo data API.

Regenerate evidence from the configured Python environment:

```bash
python scripts/dev/audit_licenses.py
```

The inventory records all declared exact pins and available installed notice
files. It is not a commercial clearance, a complete platform-binary audit or a
substitute for the licenses supplied by upstream. Review actual release artifacts,
provider terms and missing evidence before distribution. Resolve the identified
commercial restrictions before any future paid offering.
