#!/usr/bin/env python3
"""Give the unmodified Windows sidecar an application-owned image namespace."""
import argparse
import hashlib
import json
from pathlib import Path


def prepare(source, destination, receipt):
    source=Path(source);destination=Path(destination);receipt=Path(receipt)
    if source.name!='xray.exe' or destination.name!='nexusbro-tunnel.exe' or source.parent.resolve()!=destination.parent.resolve():
        raise ValueError('Only the packaged sibling Windows Xray image may be renamed')
    before=hashlib.sha256(source.read_bytes()).hexdigest()
    source.replace(destination)
    after=hashlib.sha256(destination.read_bytes()).hexdigest()
    if before!=after or source.exists():
        raise AssertionError('The namespaced sidecar differs from upstream image bytes')
    proof={'schema':1,'upstream_basename':'xray.exe','packaged_basename':destination.name,
           'source_sha256':before,'packaged_sha256':after}
    receipt.write_text(json.dumps(proof,indent=2)+'\n',encoding='utf-8')
    return proof


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',required=True);parser.add_argument('--destination',required=True);parser.add_argument('--receipt',required=True)
    args=parser.parse_args()
    print(json.dumps(prepare(args.source,args.destination,args.receipt)))
