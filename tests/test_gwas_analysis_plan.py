import json
from pathlib import Path

import pytest

from test_gwas_heritability import check, cohort, estimate


def save(root, settings):
    (root / "run.params.json").write_text(json.dumps(settings))


def prepare(root, stage="03_mvp", *extra):
    return check(root, stage, "--association-input", "--trait", "digital IMF", "--design-file",
                 str(root / "out/analysis" / (stage + ".tsv")), *extra)


def plan_inputs(cohort, plan):
    root, _, settings = cohort
    settings.update(analysis_plan=plan, pca_prefix=str(root / "pc"))
    (root / "pc.eigenvec").write_text("".join(
        f"F1 P{index:02} " + " ".join(str(index ** power) for power in range(1, 6)) + "\n"
        for index in reversed(range(80))))
    save(root, settings)
    estimate(root)
    return root, settings


def test_partial_comparison_uses_actual_pcs_and_survives_s4(cohort):
    paper = {"source": "published design", "n_samples": 80, "pcs": 5, "models": ["MLM"],
             "covariates": ["sex", "live_weight"], "threshold": "bonferroni"}
    plan = {"mode": "replication", "paper": paper, "models": ["MLM"], "pcs": 5, "covariates": []}
    root, settings = plan_inputs(cohort, plan)
    preview = check(root, "03_mvp", "--analysis-plan-status", "--trait", "digital IMF")
    assert preview.returncode == 0 and json.loads(preview.stdout)["status"] == "partial"
    assert not (root / "out/analysis").exists() and not (root / ".verify/analysis_plan.json").exists()
    request = prepare(root)
    assert request.returncode == 0 and "仅部分对照" in request.stderr
    phenotype = Path(request.stdout.strip())
    assert phenotype.is_file()
    matrix = root / "out/analysis/03_mvp.tsv"
    rows = matrix.read_text().splitlines()
    assert rows[0] == "Taxa\tPC1\tPC2\tPC3\tPC4\tPC5" and rows[3] == "P02\t2\t4\t8\t16\t32"
    result = root / "out/digital IMF.MLM.csv"
    result.write_text("SNP,CHROM,POS,digital IMF.MLM\nrs1,1,10,0.001\nrs2,1,20,0.4\n")
    verify = check(root, "03_mvp", "--trait", "digital IMF", "--pheno", str(phenotype),
                   "--csv-dir", str(result.parent), "--design-file", str(matrix), "--methods", "MLM")
    assert verify.returncode == 0, verify.stdout + verify.stderr
    (root / ".done/03_mvp.done").touch()
    settings["significance_sources"] = [{"label": "MLM", "path": str(result), "trait": "digital IMF"}]
    save(root, settings)
    summary = check(root, "04_visualize", "--summarize-results")
    assert summary.returncode == 0, summary.stdout + summary.stderr
    evidence = json.loads(summary.stdout)["analysis_designs"]["03_mvp"]
    assert evidence["status"] == "partial" and evidence["n_effective"] == {"digital IMF": 80}
    assert "live_weight" in str(evidence["differences"]) and "名单" in str(evidence["differences"])
    settings["significance_sources"][0]["threshold"] = 0.1
    save(root, settings)
    assert check(root, "04_visualize", "--summarize-results").returncode == 1
    settings["significance_sources"][0].pop("threshold")
    save(root, settings)
    assert check(root, "03_mvp", "--resume-genotypes").returncode == 0
    matrix.write_text("replaced")
    assert check(root, "03_mvp", "--resume-genotypes").returncode == 1
    assert check(root, "04_visualize", "--summarize-results").returncode == 1


def test_independent_design_reorders_covariates_and_rejects_method_or_mode_drift(cohort):
    plan = {"mode": "independent", "models": ["GEMMA", "MLM"], "pcs": 1,
            "covariates": ["weight", "sex"], "covar_file": "observed.tsv"}
    root, settings = plan_inputs(cohort, plan)
    assert prepare(root).returncode == 1
    covariates = root / "observed.tsv"
    rows = [f"P{index:02}\t{index%2}\t{index**2+100}\n" for index in reversed(range(80))]
    covariates.write_text("Taxa\tsex\tweight\n" + "".join(rows[1:]))
    assert prepare(root).returncode == 1
    covariates.write_text("Taxa\tsex\tweight\n" + "".join(rows))
    assert prepare(root, "03_mvp", "--methods", "GLM").returncode == 1
    assert prepare(root, "02_gemma").returncode == 0
    assert (root / "out/analysis/02_gemma.tsv").read_text().splitlines()[3] == "1\t109\t1\t3"
    assert prepare(root).returncode == 0
    assert (root / "out/analysis/03_mvp.tsv").read_text().splitlines()[4] == "P03\t109\t1\t3"
    assert json.loads((root / "out/analysis/03_mvp.json").read_text())["status"] == "independent"
    plan.update(mode="replication", paper={"source": "study", "n_samples": 80, "pcs": 1,
                                          "covariates": [], "models": ["MLM"]})
    save(root, settings)
    assert "另建运行目录" in prepare(root).stderr
    del settings["analysis_plan"]
    save(root, settings)
    assert check(root, "03_mvp", "--association-input").returncode == 1


def test_reference_cohort_requires_actual_ids_and_subset_reason(cohort):
    paper = {"source": "authenticated list", "sample_file": "reference.txt", "n_samples": 80,
             "covariates": [], "pcs": 0, "models": ["MLM"], "threshold": "bonferroni"}
    plan = {"mode": "replication", "paper": paper, "models": ["MLM"], "pcs": 0, "covariates": []}
    root, settings = plan_inputs(cohort, plan)
    fam = Path(settings["bfile"] + ".fam").read_text()
    settings["input_bfile"] = str(root / "input")
    (root / "input.fam").write_text(fam + "F1 other 0 0 0 -9\n")
    reference = root / "reference.txt"
    pairs = "".join(f"F1 P{index:02}\n" for index in range(80))
    reference.write_text(pairs.replace("P01", "wrong"))
    save(root, settings)
    assert "reason" in prepare(root).stderr
    plan.update(role="sensitivity", reason="按确认名单比较历史样本")
    save(root, settings)
    assert "名单不一致" in prepare(root).stderr
    reference.write_text(pairs)
    assert prepare(root).returncode == 0
    receipt = json.loads((root / "out/analysis/03_mvp.json").read_text())
    assert receipt["status"] == "design_matched" and receipt["role"] == "sensitivity"


@pytest.mark.parametrize("change", [{"mode": "replication"}, {"mode": "unknown"}, {"pcs": True},
                                    {"covariates": ["PC1"]}, {"models": []}, {"role": "sensitivity"}])
def test_unusable_analysis_plan_stops_before_estimation(cohort, change):
    root, _, settings = cohort
    settings["analysis_plan"] = {"mode": "independent", "pcs": 0, "models": ["MLM"], "covariates": [], **change}
    save(root, settings)
    assert check(root, "01.5_heritability", "--analysis-input-status").returncode == 1
