"""P0 regressions with real bcftools plugins, PLINK and generated stage scripts."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

for program, suite in [("bcftools", "WGS"), ("plink", "GWAS")]:
    if not shutil.which(program) and os.environ.get(f"SKILL_AGENT_ALLOW_SKIP_{suite}_TOOLS") == "1":
        pytest.skip(f"explicitly skipping missing {program}", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
MASK = SKILLS / "_shared/mask_zero_depth.sh"
GWAS = SKILLS / "gwas-pipeline/scripts/gwas_verify.py"
WGS = SKILLS / "wgs-expressive-pipeline/scripts/stage_verify.py"
S0 = "00_format_convert"
S05 = "00.5_qc_filter"
S4 = "04_joint_genotyping"
S5 = "05_filtering"


def execute(*args, ok=True, env=None, timeout=20):
    result = subprocess.run(args, text=True, capture_output=True, env=env, timeout=timeout)
    assert (result.returncode == 0) == ok, (result.stdout[-1200:], result.stderr[-1200:])
    return result


def fixture(path, alt="G"):
    # INFO/DP is intentionally different. DP follows GQ on the second row.
    path.write_text(
        '##fileformat=VCFv4.2\n##contig=<ID=1,length=10000>\n'
        '##FILTER=<ID=LowQual,Description="Low">\n'
        '##INFO=<ID=DP,Number=1,Type=Integer,Description="Site depth">\n'
        '##FORMAT=<ID=GT,Number=1,Type=String,Description="GT">\n'
        '##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Depth">\n'
        '##FORMAT=<ID=GQ,Number=1,Type=Integer,Description="Quality">\n'
        '#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2\tS3\tS4\tS5\n'
        f'1\t10\tv1\tA\t{alt}\t50\tPASS\tDP=50\tGT:DP:GQ\t0/0:0:0\t0/1:2:12\t1/1:4:35\t./.:0:0\t1|1:0:8\n'
        f'1\t20\tv2\tA\t{alt}\t50\tPASS\tDP=0\tGT:GQ:DP\t0/1:30:4\t0/0:22:4\t0|1:0:0\t1/1:30:5\t0/0:0:1\n'
        f'1\t30\tv3\tA\t{alt}\t50\tPASS\tDP=1\tGT:DP:GQ\t0/0:.:.\t0/1:4:35\t0/1:5:30\t1/1:4:25\t0/1:8:35\n'
        f'1\t40\tv4\tA\t{alt}\t50\tLowQual\tDP=50\tGT:DP:GQ\t0/0:0:0\t0/0:5:20\t0/1:2:10\t0/1:5:40\t0/1:3:25\n')
    return path


def report(root, stage):
    return json.loads((root / ".verify" / (stage + ".json")).read_text())


def config(root, vcf):
    data = {"vcf": str(vcf), "input_bfile": str(root / "geno"),
            "autosome_count": 18, "verifier_path": str(GWAS)}
    (root / "run.params.json").write_text(json.dumps(data))


def script(root, stage, vcf):
    name = "gwas-format-convert" if stage == S0 else "gwas-qc-filter"
    text = (SKILLS / name / "SKILL.md").read_text()
    body = text.split("## 脚本模板", 1)[1].split("#!/bin/bash\n", 1)[1].split("```")[0]
    for k, v in dict(RUN_DIR=root, PREFIX=root / "geno", IN_VCF_GZ=vcf).items():
        body = body.replace(f'{k}="..."', f'{k}="{v}"')
    script_path = root / (stage + ".sh")
    script_path.write_text(body)
    return script_path


def verify(root, stage, ok=True, env=None, samples="S1,S2,S3,S4,S5"):
    return execute(sys.executable, WGS, "--stage", stage, "--run-dir", root,
                   "--samples", samples, "--prefix", "co", ok=ok, env=env)


def test_s0_masks_zero_only_and_refuses_stale_inputs(tmp_path):
    vcf = fixture(tmp_path / "original input.vcf")
    config(tmp_path, vcf)
    execute("bash", script(tmp_path, S0, vcf))
    rep = report(tmp_path, S0)
    assert rep["status"] == "PASS"
    q = rep["genotype_qc"]["vcf"]
    assert (q["records"], q["selected"], q["called"]) == (4, 3, 14)
    assert (q["dp_zero_called"], q["missing_after_dp0"], q["mask_mismatches"]) == (3, 4, 0)
    assert (q["dp_unknown_called"], q["dp_1_2_called"]) == (1, 2)
    assert (q["gq_zero_called"], q["gq_lt20_called"], q["gq_unknown_called"]) == (3, 5, 1)
    assert q["by_sample"]["S1"]["dp_zero_called"] == 1
    assert q["by_sample"]["S4"]["missing"] == 1
    # Verify a real BED independently, including partial bytes and a phased call.
    execute("plink", "--bfile", tmp_path / "geno", "--missing", "--out", tmp_path / "qc")
    assert [int(line.split()[2]) for line in (tmp_path / "qc.lmiss").read_text().splitlines()[1:]] == [3, 1, 0]
    qc = script(tmp_path, S05, vcf)
    execute("bash", qc)
    assert report(tmp_path, S05)["pass"]
    bed = tmp_path / "geno.bed"
    data = bed.read_bytes()
    bed.write_bytes(data[:3] + bytes([data[3] ^ 1]) + data[4:])
    execute("bash", qc, ok=False)
    assert (tmp_path / ".failed" / (S05 + ".failed")).exists()
    assert not (tmp_path / ".done" / (S05 + ".done")).exists()


def test_reconversion_invalidates_qc_and_downstream(tmp_path):
    vcf = fixture(tmp_path / "in.vcf")
    config(tmp_path, vcf)
    s0 = script(tmp_path, S0, vcf)
    qc = script(tmp_path, S05, vcf)
    execute("bash", s0)
    execute("bash", qc)
    current = report(tmp_path, S05)
    assert current["conversion_files"] == report(tmp_path, S0)["source_files"]
    check = [sys.executable, GWAS, "--run-dir", tmp_path, "--resume-genotypes", "--stage"]
    preflight = [sys.executable, GWAS, "--run-dir", tmp_path, "--analysis-input-status", "--stage", "01_kinship_pca"]
    execute(*check, S05)
    execute(*preflight)
    execute("bash", s0)
    execute(*check, S05, ok=False)
    execute(*preflight, ok=False)
    execute("bash", qc)
    execute(*check, S05)
    (tmp_path / "geno.wy1.snp.bed").touch()
    execute(*check, S05, ok=False)
    execute(*preflight, ok=False)


@pytest.mark.parametrize("name,variable", [("gwas-kinship-pca", "BFILE"),
                                            ("gwas-gemma", "BFILE"), ("gwas-mvp", "PREFIX")])
def test_downstream_templates_use_configured_qc_prefix(tmp_path, name, variable):
    prefix = tmp_path / "custom QC.v2"
    (tmp_path / "run.params.json").write_text(json.dumps({"bfile": str(prefix)}))
    doc = (SKILLS / name / "SKILL.md").read_text()
    value = next(line for line in doc.splitlines() if line.startswith(variable + '="$(python')
                 and '["bfile"]' in line)
    result = execute("bash", "-ec", 'RUN_DIR="$1"\n' + value + '\necho "$' + variable + '"',
                     "bash", tmp_path)
    assert result.stdout.strip() == str(prefix)


def test_direct_import_cannot_bypass_bed_gate(tmp_path):
    vcf = fixture(tmp_path / "in.vcf")
    config(tmp_path, vcf)
    execute("plink", "--vcf", vcf, "--vcf-filter", "--double-id", "--make-bed",
            "--out", tmp_path / "geno")
    execute(sys.executable, GWAS, "--stage", S0, "--run-dir", tmp_path,
            "--prefix", tmp_path / "geno", "--vcf", vcf, ok=False)
    rep = report(tmp_path, S0)
    assert "vcf.dp_zero_mask" in rep["hard_failures"]
    assert rep["genotype_qc"]["vcf"]["mask_mismatches"] == 3
    assert rep["status"] == "FAIL"


def test_missing_quality_is_not_auto_downgraded(tmp_path):
    vcf = fixture(tmp_path / "in.vcf")
    vcf.write_text(vcf.read_text().replace("GQ", "XX"))
    config(tmp_path, vcf)
    execute("bash", script(tmp_path, S0, vcf), ok=False)
    rep = report(tmp_path, S0)
    assert rep["status"] == "INCOMPLETE" and "vcf.quality" in rep["hard_failures"]
    assert not (tmp_path / ".done" / (S0 + ".done")).exists()
    assert (tmp_path / ".failed" / (S0 + ".failed")).exists()


def test_missing_dp_stops_pipeline_before_plink_success(tmp_path):
    vcf = fixture(tmp_path / "in.vcf")
    vcf.write_text(vcf.read_text().replace("DP", "XX"))
    config(tmp_path, vcf)
    execute("bash", script(tmp_path, S0, vcf), ok=False)
    assert (tmp_path / ".failed" / (S0 + ".failed")).exists()
    assert not (tmp_path / ".done" / (S0 + ".done")).exists()


def test_quality_must_be_observed_on_the_same_usable_call(tmp_path):
    vcf = fixture(tmp_path / "in.vcf")
    # S1 has GQ only at DP=0 or unknown depth, and another call with DP but no GQ.
    vcf.write_text(vcf.read_text().replace("0/1:30:4", "0/1:.:4").replace("0/0:.:.", "0/0:.:30"))
    config(tmp_path, vcf)
    execute("bash", script(tmp_path, S0, vcf), ok=False)
    rep = report(tmp_path, S0)
    assert rep["status"] == "INCOMPLETE"
    assert rep["genotype_qc"]["vcf"]["by_sample"]["S1"]["dp_gq_assessed"] == 0


def test_wgs_zero_depth_rejected_until_masked_and_reindexed(tmp_path):
    from test_error_learning import agent

    tools = agent(tmp_path).tools
    command = f'python "{WGS}" --stage {S5} --run-dir . --samples S1,S2,S3,S4,S5 --prefix co --quiet'
    out = tmp_path / "out"
    out.mkdir()
    for label, alt in (("snp", "G"), ("indel", "AG")):
        vcf = fixture(out / f"{label}.vcf", alt)
        dest = out / f"co.{label}.filter.vcf.gz"
        execute("bcftools", "view", "-Oz", "-o", dest, vcf)
        execute("bcftools", "index", "-t", dest)
    failed = tools.execute("Bash", {"command": command})
    assert failed.is_error and "check-zero-depth" in failed.content
    assert {"snp.dp_zero", "indel.dp_zero"} <= set(report(tmp_path, S5)["hard_failures"])
    for label in ("snp", "indel"):
        dest = out / f"co.{label}.filter.vcf.gz"
        execute("bash", MASK, "wgs", out / f"{label}.vcf", dest)
        row = execute("bcftools", "query", "-r", "1:10-10", "-f",
                      "%AC %AN %AF %NS[ %GT]\n", dest).stdout.split()
        assert row[:4] == ["3", "4", "0.75", "2"]
        assert row[4:] == ["./.", "0/1", "1/1", "./.", "./."]
    validated = tools.execute("Bash", {"command": command})
    assert not validated.is_error, validated.content
    depth, = [row for row in tools.learning.rows() if row["kind"] == "check-zero-depth"]
    assert depth["failures"] == 1 and depth["recoveries"] == 1
    rep = report(tmp_path, S5)
    assert rep["status"] == "PASS"
    for tag in ("snp", "indel"):
        stats = rep["genotype_qc"][tag]
        assert stats["dp_zero_called"] == stats["dp_zero_nonpass_called"] == 0
        assert stats["dp_zero_missing"] == 4 and stats["dp_gq_assessed"] == 10
        assert stats["passed"] == 3 and stats["records"] == 4


@pytest.mark.parametrize("fault", ["timeout", "partial", "exit124"])
def test_interrupted_stream_never_passes(tmp_path, fault):
    out = tmp_path / "out"
    out.mkdir()
    (out / "co.genomicsdb").mkdir()
    vcf = fixture(tmp_path / "in.vcf")
    execute("bcftools", "view", "-Oz", "-o", out / "co.vcf.gz", vcf)
    execute("bcftools", "index", "-t", out / "co.vcf.gz")
    wrapper = tmp_path / "bcftools"
    real = shutil.which("bcftools")
    action = {"timeout": "exec sleep 20", "partial": "exit 1", "exit124": "exit 124"}[fault]
    wrapper.write_text(f'#!/bin/bash\nif [ "$1" = query ]; then\n'
                       f'  "{real}" "$@" | head -n 1\n  {action}\nfi\nexec "{real}" "$@"\n')
    wrapper.chmod(0o700)
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"],
               TRAITPILOT_VCF_TIMEOUT="1")
    started = time.monotonic()
    verify(tmp_path, S4, ok=False, env=env)
    assert time.monotonic() - started < 10
    rep = report(tmp_path, S4)
    assert not rep["pass"] and rep["status"] == "INCOMPLETE"
    assert "joint.genotypes" in rep["incomplete_checks"]


def test_partial_cohort_cannot_be_certified(tmp_path):
    (tmp_path / "run.params.json").write_text(json.dumps({"sample_names": ["S1", "S2"]}))
    stage = "03_haplotypecaller"
    verify(tmp_path, stage, samples="S1", ok=False)
    assert "samples.cohort" in report(tmp_path, stage + ".partial")["hard_failures"]
    original = tmp_path / ".verify" / (stage + ".json")
    assert not original.exists()
    original.write_text('{"pass":true,"previous":"full cohort"}')
    verify(tmp_path, stage, samples="S2", ok=False)
    assert report(tmp_path, stage)["previous"] == "full cohort"
