"""Offline, blinded pathway benchmark. Never load reference terms until all predictions are frozen."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/_shared"))
from gene_sets import Library
from biological_review import decisions

DATA = {"GO": "Gene ontology/GO_terms.csv", "NeST": "NeST/NeST.tsv", "MSigDB": "MsigDB/MsigDB.csv"}


def read_gmt(path):
    for line in path.read_text().splitlines():
        name, _, *genes = line.rstrip().split("\t")
        label, ident = name.rsplit(" ", 1)
        if not re.fullmatch(r"R-HSA-\d+", ident):
            raise ValueError("需要 Enrichr Reactome_2022 人类 GMT")
        yield "REAC:" + ident, label, genes


def sets(root, name):
    path = root / "Datasets" / DATA[name]
    with path.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f, delimiter="\t" if path.suffix == ".tsv" else ",", skipinitialspace=True):
            yield set(row["Genes"].replace(",", " ").split())


def evaluate(root, path, out):
    out.mkdir(parents=True, exist_ok=True)
    lib = Library(read_gmt(path))
    output = {}
    predictions = []
    for dataset in DATA:
        counter = Counter()
        for i, genes in enumerate(sets(root, dataset)):
            rows = lib.test(genes)
            mapped = len(genes & lib.background)
            raw = [r for r in rows if r["p"] <= 0.05 and r["overlap"] >= 2]
            final = [r for r in raw if r["q"] <= 0.05 and mapped >= 3]
            claims = decisions("homo_sapiens", dataset, [], {"status": "tested", "terms": final}, {}, [])
            verified = [r["value"] for r in claims if r["status"] == "supported"]
            if set(verified) != {r["id"] for r in final}:
                raise ValueError("核验与获准条目不一致")
            predictions.append(
                dict(
                    dataset=dataset,
                    row=i,
                    genes=len(genes),
                    mapped=mapped,
                    raw=[r["id"] for r in raw],
                    verified=verified,
                    top=final[0]["id"] if final else None,
                )
            )
            counter.update(
                sets=1,
                testable=int(mapped >= 3),
                raw_any=int(bool(raw)),
                retained_any=int(bool(final)),
                raw_terms=len(raw),
                retained_terms=len(final),
            )
        output[dataset] = dict(counter)
    frozen = out / "predictions.json"
    frozen.write_text(json.dumps(predictions, indent=1))
    # MSigDB reference is a secondary concordance measure, not independent biological truth.
    expected = json.loads((root / "GSEATerms/MsigDB.EnrichTerms.Allsignificant.json").read_text())
    subset = [r for r in json.loads(frozen.read_text()) if r["dataset"] == "MSigDB"]
    if len(expected) != len(subset):
        raise ValueError("MSigDB 参考表长度不一致")
    metrics = {}
    for method in ("raw", "verified"):
        counts = Counter()
        for row, reference in zip(subset, expected):
            ref = {v["native"] for v in reference if v["native"] in lib.terms}
            predicted = set(row[method])
            counts.update(
                shared=len(ref & predicted),
                predicted=len(predicted),
                reference=len(ref),
                hit_sets=int(bool(ref & predicted)),
            )
        metrics[method] = dict(
            **counts,
            precision=counts["shared"] / max(1, counts["predicted"]),
            recall=counts["shared"] / max(1, counts["reference"]),
        )
    result = dict(
        library_sha256=sha256(path.read_bytes()).hexdigest(),
        background=len(lib.background),
        terms=len(lib.sizes),
        datasets=output,
        msigdb_reactome=metrics,
        predictions_sha256=sha256(frozen.read_bytes()).hexdigest(),
    )
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("geneagent", type=Path)
    p.add_argument("reactome_gmt", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    print(json.dumps(evaluate(args.geneagent, args.reactome_gmt, args.out), indent=2))
