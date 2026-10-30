#!/usr/bin/env python3
"""Inventory pinned Python license evidence; never infer commercial clearance."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as metadata
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def license_label(dist, texts):
    expression = dist.metadata.get("License-Expression")
    legacy = dist.metadata.get("License", "")
    combined = "\n".join(texts)
    if 'Commons Clause' in combined:
        return 'Apache-2.0 WITH Commons-Clause', 'commercial-permission-required'
    if expression:
        label = expression
    elif legacy and len(legacy) < 150:
        label = legacy.strip()
    elif any('MIT License' in t[:250] for t in texts):
        label = 'MIT'
    elif any('Apache License' in t[:250] for t in texts):
        label = 'Apache-2.0'
    else:
        classifiers = [c.removeprefix('License :: ') for c in dist.metadata.get_all('Classifier', []) if c.startswith('License :: ')]
        label = '; '.join(classifiers) or 'UNKNOWN: inspect retained license text'
    if canonical(dist.metadata['Name']) == 'yfinance':
        return label, 'market-data-rights-review-required'
    if re.search(r'AGPL|GPL|MPL|LGPL|dependency licenses',label,re.I):
        return label, 'component-obligations-review-required'
    return label, 'notice-review-required' if texts else 'license-evidence-review-required'


def inventory(output):
    pins = {}
    for path in sorted((ROOT / 'requirements').iterdir()):
        for name, version in re.findall(r'^([A-Za-z0-9_.-]+)==([^\s;\\]+)', path.read_text(), re.M):
            pins.setdefault((canonical(name),version), []).append(path.relative_to(ROOT).as_posix())
    rows = []
    for (name, version), profiles in sorted(pins.items()):
        row = dict(name=name, version=version, declared_in=profiles, license='UNKNOWN',
                   review='not-installed-at-pinned-version', license_files=[], project_urls=[])
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            rows.append(row)
            continue
        if dist.version != version:
            rows.append(row)
            continue
        texts = []
        for entry in sorted(dist.files or [],key=str):
            parts=Path(str(entry)).parts
            if not any(part.endswith('.dist-info') for part in parts):
                continue
            # Retain only shipped notices, not metadata containing local install URLs.
            if not any(word in part.lower() for part in parts if not part.endswith('.dist-info') for word in ('license','licence','copying','notice','copyright')):
                continue
            body=dist.locate_file(entry).read_bytes()
            if '..' in parts or Path(str(entry)).is_absolute():
                raise ValueError('Unsafe distribution notice path')
            relative=Path('third-party') / f'{name}-{version}' / 'wheel' / Path(*parts)
            target=output/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(body)
            row['license_files'].append(dict(path=relative.as_posix(),sha256=hashlib.sha256(body).hexdigest()))
            texts.append(body.decode('utf-8',errors='replace'))
        legacy=dist.metadata.get('License','')
        if len(legacy)>150:
            body=legacy.encode()
            relative=Path('third-party')/f'{name}-{version}'/'METADATA-LICENSE.txt'
            target=output/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(body)
            row['license_files'].append(dict(path=relative.as_posix(),sha256=hashlib.sha256(body).hexdigest()))
            texts.append(legacy)
        row['license'],row['review']=license_label(dist,texts)
        row['project_urls']=dist.metadata.get_all('Project-URL', [])
        rows.append(row)
    report=dict(scope='All exact pins declared in requirements profiles; installed Python artifacts only. OS libraries, browser, OCR, data-provider rights and other platform wheels require separate review.',
                commercial_clearance=False,packages=rows)
    output.mkdir(parents=True,exist_ok=True)
    (output/'dependency-inventory.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'legal')
    args=parser.parse_args()
    rows=inventory(args.output)
    print(json.dumps(dict(pinned_packages=len(rows),evidence_available=sum(bool(r['license_files']) for r in rows),
                          missing_pinned_installations=sum(r['review']=='not-installed-at-pinned-version' for r in rows),
                          commercial_clearance=False)))


if __name__=='__main__':
    main()
