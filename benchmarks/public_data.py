"""Small repeatable public benchmark. All downloads and outputs stay below --work."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from bole_intents import read_archive

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
BREEDING = SKILLS / "genomic-breeding/scripts"
MOUSE = "https://raw.githubusercontent.com/genetics-statistics/GEMMA/master/example/mouse_hs1940."
DATA = {
    "bole.zip": ("https://codeload.github.com/ChongxiaoLiang/BOLE/zip/refs/heads/main",
                 "dc45167d7375a49b4b8cedcd1b50dc0f0b58abb30e137be61635e075d7fcca60"),
    "mouse.bed": (MOUSE + "bed", "82ae9049806a896b12547fe892a85465949005bca8f7e855fdb2b0ea558936d2"),
    "mouse.bim": (MOUSE + "bim", "86d28fb5bda51b33972366218f5ad834de937ce55e444fb1a682e77e3adc9cf1"),
    "mouse.fam": (MOUSE + "fam", "8b23d60fd5f25a004b3725f6f0c66001b3ddc8a58aca07525b005529b0e1f54c"),
    "wheat.RData": ("https://raw.githubusercontent.com/gdlc/BGLR-R/master/data/wheat.RData",
                    "8710523389007dd8b7c88a5deb74ee16aea0bae158496bc11f0626fb43b5ea21"),
}


def prepare(work, fetch):
    for name, (url, checksum) in DATA.items():
        path = work / name
        if not path.exists() and fetch:
            subprocess.run(["curl", "--max-time", "90", "-fsSL", "--retry", "2", url, "-o", str(path)], check=True)
        if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError(f"{name} 内容变化，先核对来源和版本")
    read_archive(work / "bole.zip")
    for ext in ("bed", "bim"):
        shutil.copyfile(work / f"mouse.{ext}", work / f"cd8.{ext}")
    # GEMMA ships a multi-phenotype FAM. Preserve the first trait in a separate standard FAM.
    families = set()
    with (work / "cd8.fam").open("w") as fam, (work / "mouse.tsv").open("w") as pheno, (
            work / "one_per_family.keep").open("w") as keep:
        print("FID\tIID\tCD8\tfamily", file=pheno)
        for line in (work / "mouse.fam").read_text().splitlines():
            cells = line.split()
            print(*cells[:6], sep="\t", file=fam)
            print(cells[0], cells[1], cells[5], cells[0], sep="\t", file=pheno)
            if cells[0] not in families:
                print(*cells[:2], file=keep)
                families.add(cells[0])
    subprocess.run(["Rscript", Path(__file__).with_name("prepare_wheat.R"), work], check=True)


def run(work, *argv):
    subprocess.run(list(map(str, argv)), cwd=work, check=True)


def evaluate(work, args):
    py = sys.executable
    if args.heritability:
        params = dict(bfile=str(work / "cd8"), trait="CD8",
                      heritability=dict(autosome_count=19, pheno=str(work / "mouse.tsv"), traits=["CD8"]))
        h2root = work / "mouse_h2"
        h2root.mkdir(exist_ok=True)
        (h2root / "run.params.json").write_text(json.dumps(params))
        run(work, py, SKILLS / "gwas-heritability/scripts/heritability.py", "--run-dir", h2root)
        fit = json.loads((h2root / "out/heritability/summary.json").read_text())["traits"]["CD8"]
        if fit["n"] != 1410 or fit["decision"] != "continue" or not 0.76 < fit["h2"] < 0.78:
            raise ValueError("CD8 遗传力回归基准变化")
    run(work, py, BREEDING / "breeding.py", "--bfile", "cd8", "--pheno", "mouse.tsv",
        "--trait", "CD8", "--group", "family", "--out-dir", "mouse_result")
    run(work, py, BREEDING / "breeding.py", "--markers", "wheat.tsv", "--binary", "--pheno", "yield.tsv",
        "--trait", "yield", "--out-dir", "wheat_result", *(["--six-models"] if args.six_models else []))
    results = {}
    if args.heritability:
        results["CD8_h2"] = [fit["h2"], fit["ci_low"], fit["ci_high"]]
    for prefix, observed, missing in (("mouse", 1410, 530), ("wheat", 599, 0)):
        out = work / (prefix + "_result")
        meta = json.loads((out / "breeding.json").read_text())
        with (out / "predictions.tsv").open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        known = [r for r in rows if r["fold"] != "new"]
        if len(known) != observed or len(rows) != observed + missing or meta["new"] != missing:
            raise ValueError("预测样本数错误")
        if prefix == "mouse" and len({(r["FID"], r["fold"]) for r in known}) != len({r["FID"] for r in known}):
            raise ValueError("同家系跨折")
        if not (0.58 < meta["oof"]["r"] < 0.60 if prefix == "mouse" else 0.48 < meta["oof"]["r"] < 0.51):
            raise ValueError("GBLUP 结果偏离该固定数据的回归基准")
        if prefix == "wheat" and args.six_models and len(meta["comparison"]) != 6:
            raise ValueError("模型结果不完整")
        results[prefix] = {m: r["r"] for m, r in meta["comparison"].items()}
    if args.structure:
        # Explicitly construct a reduced test panel. This is not the CD8 training cohort.
        run(work, "plink", "--bfile", "cd8", "--chr-set", 19, "--chr", "1-19", "--keep", "one_per_family.keep",
            "--make-founders", "--make-bed", "--out", "structure_demo")
        run(work, py, BREEDING / "structure.py", "--bfile", "structure_demo", "--autosomes", 19,
            "--k", 1, 2, "--folds", 3, "--out-dir", "panel_result")
        results["structure"] = json.loads((work / "panel_result/structure.json").read_text())["cv"]
    if args.online:
        (work / "rs334.tsv").write_text("trait\tsnp\tchrom\tpos\tref\talt\nsickle_cell\trs334\t11\t5227002\tT\tA\n")
        (work / "rs334.json").write_text(json.dumps(dict(species="homo_sapiens", assembly="GRCh38",
                                                        online=True, literature_term="sickle cell")))
        cmd = [py, SKILLS / "gwas-functional-annotation/scripts/annotate.py", "--config", "rs334.json",
               "--signals", "rs334.tsv", "--out-dir", "rs334_result"]
        run(work, *cmd)
        run(work, *cmd, "--verify-only")
        data = json.loads((work / "rs334_result/evidence.json").read_text())
        gene = data["sites"][0]["candidates"]["HBB"]
        if (not any("missense_variant" in t["consequence_terms"] and t.get("amino_acids") == "E/V"
                    and t.get("protein_start") == 7 for t in gene["transcripts"])
                or not any(p["accession"] == "P68871" for p in gene["uniprot"]) or not gene["literature_leads"]):
            raise ValueError("rs334 外部证据未通过正对照")
        results["rs334"] = "HBB E7V, P68871"
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--online", action="store_true")
    p.add_argument("--six-models", action="store_true")
    p.add_argument("--heritability", action="store_true")
    p.add_argument("--structure", action="store_true")
    args = p.parse_args()
    os.environ["OPENBLAS_NUM_THREADS"] = os.environ["OMP_NUM_THREADS"] = "1"
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    prepare(work, args.fetch)
    evaluate(work, args)
