"""Exercise estimation, resume, and preflight with controlled variance patterns."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest


ROOT = Path(__file__).resolve().parents[1]
STAGE = "01.5_heritability"
ESTIMATE = ROOT / "skills/gwas-heritability/scripts/heritability.py"
VERIFY = ROOT / "skills/gwas-pipeline/scripts/gwas_verify.py"


def run(cmd, root, *, env=None):
    env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", **(env or {})}
    return subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, timeout=30)


def check(run_dir, stage, *args):
    return run([sys.executable, str(VERIFY), "--run-dir", str(run_dir), "--stage", stage, *args], run_dir)


@pytest.fixture
def cohort(tmp_path):
    run_dir = tmp_path / "run with spaces"
    run_dir.mkdir()
    bfile = run_dir / "cohort.3.snp"
    ids = [("F1", f"P{i:02}") for i in range(80)]
    Path(f"{bfile}.fam").write_text("".join(f"{fid} {iid} 0 0 0 -9\n" for fid, iid in ids))
    Path(f"{bfile}.bed").write_bytes(b"\x6c\x1b\x01" + bytes(20))
    Path(f"{bfile}.bim").write_text("1 rs1 0 1 A G\n")

    # A controlled GRM with different variances in two groups. Reverse its
    # sample order so a positional join would swap the low and high traits.
    grm_diag = np.repeat([0.10, 1.90], 40)
    grm = run_dir / "kinship"
    Path(f"{grm}.grm.id").write_text("".join(f"{fid} {iid}\n" for fid, iid in reversed(ids)))
    triangle = np.tril_indices(len(ids))
    np.diag(grm_diag[::-1])[triangle].astype("<f4").tofile(f"{grm}.grm.bin")
    np.full(len(triangle[0]), 1000, dtype="<f4").tofile(f"{grm}.grm.N.bin")

    y = np.tile([-1.0, -0.5, 0.5, 1.0], 20)
    low = y * np.repeat([1, 0.01], 40)
    high = y * np.repeat([0.25, 1], 40)
    pheno = run_dir / "phenotype.tsv"
    pheno.write_text("Taxa\tlow\tuncertain\tdigital IMF\n" + "".join(
        f"{ids[i][1]}\t{low[i]}\t{y[i]}\t{high[i]}\n" for i in range(len(ids) - 1, -1, -1)))
    settings = {"verifier_path": str(VERIFY), "bfile": str(bfile), "grm_prefix": str(grm),
                "heritability": {"pheno": str(pheno)}}
    (run_dir / "run.params.json").write_text(json.dumps(settings))
    return run_dir, bfile, settings


def estimate(run_dir):
    result = run([sys.executable, str(ESTIMATE), "--run-dir", str(run_dir)], run_dir)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (run_dir / ".done" / f"{STAGE}.done").is_file()
    return json.loads((run_dir / "out/heritability/summary.json").read_text())


def test_mixed_traits_use_ids_and_screen_before_association(cohort):
    run_dir, bfile, settings = cohort
    settings["trait"] = "low"
    (run_dir / "run.params.json").write_text(json.dumps(settings))
    summary = estimate(run_dir)
    models = summary["traits"]
    assert models["low"]["ci_high"] < 0.10
    assert models["low"]["decision"] == "skip"
    assert models["uncertain"]["h2"] < 0.10 <= models["uncertain"]["ci_high"]
    assert models["uncertain"]["decision"] == "uncertain"
    assert models["digital IMF"]["decision"] == "continue"

    blocked = check(run_dir, "02_gemma", "--association-input", "--bfile", str(bfile), "--trait", "low")
    assert blocked.returncode == 1 and "（skip）" in blocked.stderr
    gemma = check(run_dir, "02_gemma", "--association-input", "--bfile", str(bfile), "--trait", "digital IMF")
    assert gemma.returncode == 0, gemma.stderr
    assert Path(gemma.stdout.strip()).read_text().splitlines()[:4] == ["-0.25", "-0.125", "0.125", "0.25"]
    mvp = check(run_dir, "03_mvp", "--association-input", "--bfile", str(bfile), "--trait", "")
    assert mvp.returncode == 0, mvp.stderr
    assert Path(mvp.stdout.strip()).read_text().splitlines()[0] == "Taxa\tuncertain\tdigital IMF"

    # A downstream file changed after screening may never silently replace the phenotype.
    with Path(gemma.stdout.strip()).open("a") as handle:
        handle.write("0\n")
    edited = check(run_dir, "02_gemma", "--association-input", "--trait", "digital IMF")
    assert edited.returncode == 1 and "已改动" in edited.stderr


def test_all_low_is_completed_and_templates_never_start_association(cohort):
    run_dir, bfile, settings = cohort
    settings["heritability"]["traits"] = ["low"]
    (run_dir / "run.params.json").write_text(json.dumps(settings))
    estimate(run_dir)
    status = check(run_dir, STAGE, "--heritability-status")
    assert status.returncode == 0 and json.loads(status.stdout)["skip_gwas"] is True

    bin_dir = run_dir / "bin"
    bin_dir.mkdir()
    (bin_dir / "python").symlink_to(sys.executable)
    for tool in ("gemma", "Rscript"):
        command = bin_dir / tool
        command.write_text('#!/bin/bash\ntouch -- "$ASSOC_MARKER"\nexit 99\n')
        command.chmod(0o755)
    started = run_dir / "association.started"
    env = {"PATH": str(bin_dir) + os.pathsep + os.environ["PATH"], "ASSOC_MARKER": str(started)}
    for tool, script_name, prefix in (("gwas-gemma", "02_gemma", str(bfile).removesuffix(".3.snp")),
                                      ("gwas-mvp", "03_mvp", str(bfile))):
        skill = (ROOT / "skills" / tool / "SKILL.md").read_text()
        template = re.search(r"```bash\n(#!/bin/bash.*?\n)```", skill, re.S)[1]
        script = run_dir / f"{script_name}.sh"
        script.write_text(template.replace('RUN_DIR="..."', f'RUN_DIR="{run_dir}"')
                          .replace('PREFIX="..."', f'PREFIX="{prefix}"'))
        proc = run(["bash", str(script)], run_dir, env=env)
        assert proc.returncode == 1 and "跳过 GWAS" in proc.stderr
        assert not (run_dir / ".done" / f"{script_name}.done").exists()
    assert not started.exists()

    # The same successful skip remains a terminal state when resuming the pipeline.
    skill = (ROOT / "skills/gwas-pipeline/SKILL.md").read_text()
    resume = next(body for body in re.findall(r"```bash\n(.*?)```", skill, re.S)
                  if 'GATED_STAGES=' in body)
    (run_dir / "scripts").mkdir()
    (run_dir / "scripts" / f"{STAGE}.sh").touch()
    proc = run(["bash", "-c", 'RUN_DIR="$1"\n' + resume, "bash", str(run_dir)], run_dir, env=env)
    assert proc.returncode == 0 and "本轮跳过 GWAS" in proc.stdout


def test_changed_threshold_requires_a_new_estimate(cohort):
    run_dir, _, settings = cohort
    estimate(run_dir)
    settings["heritability"]["threshold"] = 0
    (run_dir / "run.params.json").write_text(json.dumps(settings))
    stale = check(run_dir, "02_gemma", "--association-input", "--trait", "low")
    assert stale.returncode == 1 and "请重跑 S1.5" in stale.stderr
    summary = estimate(run_dir)
    assert summary["traits"]["low"]["decision"] == "continue"
    allowed = check(run_dir, "02_gemma", "--association-input", "--trait", "low")
    assert allowed.returncode == 0 and Path(allowed.stdout.strip()).is_file()


def test_failed_refit_invalidates_the_old_done_marker(cohort):
    run_dir, _, settings = cohort
    estimate(run_dir)
    settings["heritability"]["traits"] = ["missing"]
    (run_dir / "run.params.json").write_text(json.dumps(settings))
    result = run([sys.executable, str(ESTIMATE), "--run-dir", str(run_dir)], run_dir)
    assert result.returncode == 1 and "找不到请求的性状列" in result.stderr
    assert not (run_dir / ".done" / f"{STAGE}.done").exists()
    assert (run_dir / ".failed" / f"{STAGE}.failed").is_file()
    status = check(run_dir, STAGE, "--heritability-status")
    assert status.returncode == 1 and "还未成功完成" in status.stderr
