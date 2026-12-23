"""Public, single-request evaluation via the ordinary TraitPilot CLI. No replacement tools."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / ".skill-agent/benchmarks"


def mouse():
    prefix = "../boletest/mouse"
    return dict(
        species="mus_musculus",
        assembly="unknown",
        autosomes=19,
        bfile=prefix,
        traits={
            "CD8": {"fam_column": 6, "literature_term": "CD8"},
            "MCH": {"fam_column": 11, "literature_term": "hemoglobin"},
        },
        allow_missing=True,
        threads=8,
        shards=4,
        qc=dict(maf=0.01, geno=0.1),
        annotation=dict(
            online=True, assembly="GRCm39", remap_by_rsid=True, max_leads=4, max_queries=26, flank_bp=15000
        ),
        sha256={
            prefix + "." + ext: h
            for ext, h in {
                "bed": "82ae9049806a896b12547fe892a85465949005bca8f7e855fdb2b0ea558936d2",
                "bim": "86d28fb5bda51b33972366218f5ad834de937ce55e444fb1a682e77e3adc9cf1",
                "fam": "8b23d60fd5f25a004b3725f6f0c66001b3ddc8a58aca07525b005529b0e1f54c",
            }.items()
        },
    )


def pig():
    base = "../yang-seven/"
    data = base + "data/"
    spec = dict(species="sus_scrofa", assembly="Sscrofa11.1")
    levels = dict(ttn=4.55, ltn=4.81, rtn=4.79, bf=4.67, lmd=5.36, lmp=5.50, tpd=6.10)
    traits = {}
    for t, value in levels.items():
        traits[t] = dict(
            pheno=dict(path=data + t + ".phe", header=False),
            covar=dict(path=data + t + ".cov", header=False),
            p=10**-value,
            reference=dict(path=base + "ref/" + t + ".pvalue", header=False, chrom=2, pos=3, p=4, **spec),
        )
        if t in ("bf", "lmd", "lmp"):
            traits[t]["qcovar"] = dict(path=data + t + ".qcov", header=False)
    return dict(
        **spec,
        autosomes=18,
        bfile=base + "tagged/3000_gwas_ok",
        grm=data + "pig_grm",
        annotation=dict(gff=data + "pig.gff3.gz", flank_bp=100000),
        allow_missing=True,
        sensitivity="omit_quantitative",
        traits=traits,
        h2_threshold=0,
        threads=40,
        shards=8
    )


def boundary():
    # Deliberately extreme thresholds to test skip/uncertain and zero hits, not a scientific design.
    spec = mouse()
    del spec["annotation"]
    spec.update(h2_threshold=0.68, significance={"p": 1e-40})
    return spec


def main():
    p = argparse.ArgumentParser()
    presets = {"mouse": mouse, "pig": pig, "boundary": boundary}
    p.add_argument("dataset", choices=presets)
    p.add_argument("name")
    p.add_argument("--prepare-only", action="store_true")
    args = p.parse_args()
    if not args.name.isidentifier():
        p.error("name 必须是独立运行名称")
    d = BASE / "general"
    d.mkdir(parents=True, exist_ok=True)
    manifest = d / (args.name + ".json")
    with manifest.open("x", encoding="utf-8") as f:
        json.dump(presets[args.dataset](), f, indent=2)
    if args.prepare_only:
        print(manifest)
        return
    with manifest.with_suffix(".log").open("x") as out:
        cmd = [
            sys.executable,
            "run.py",
            "--no-stream",
            "--max-turns",
            "24",
            "--max-seconds",
            "10000",
            "chat",
            "-p",
            "/gwas-run " + str(manifest.relative_to(ROOT)),
        ]
        print(" ".join(cmd), flush=True)
        rc = subprocess.run(
            cmd, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT
        ).returncode
    if rc:
        sys.exit(rc)
    folder = manifest.with_suffix(".run")
    events = [json.loads(line) for line in (folder / ".events.jsonl").read_text().splitlines()]
    report = json.loads((folder / "report/summary.json").read_text())
    if events[-1].get("next", "incomplete") is not None or not (folder / ".stages/report.json").exists():
        sys.exit("缺少完成凭据")
    print(
        json.dumps(
            dict(
                actions=[e["action"] for e in events],
                traits=list(report),
                failures=sum(not e["ok"] for e in events),
            )
        )
    )


if __name__ == "__main__":
    main()
