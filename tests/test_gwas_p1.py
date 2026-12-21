"""Regressions for missing model hits, overlapping genes and sample QC evidence."""
import csv
import json
from pathlib import Path
import sys

import pytest

from test_genotype_qc import GWAS, S0, S05, config, execute, fixture, report, script

SHARED = Path(__file__).resolve().parents[1] / "skills" / "_shared"
sys.path.insert(0, str(SHARED))
from gwas_qc_evidence import hwe_metrics, related_pairs  # noqa: E402
from gwas_result_evidence import candidate_genes  # noqa: E402


def test_s4_uses_named_p_and_unions_all_finished_models(tmp_path):
    models = []
    verify = tmp_path / ".verify"
    done = tmp_path / ".done"
    verify.mkdir()
    done.mkdir()
    from genotype_qc import file_id
    for stage, label, ext in [("02_gemma", "GEMMA", ".txt"), ("03_mvp", "GLM", ".csv")]:
        path = tmp_path / (label + ext)
        column = "p_wald" if label == "GEMMA" else "IMF.GLM"
        if label == "GEMMA":
            path.write_text("chr rs ps p_wald se\n1 x 10 .0001 .9\n1 z 20 .2 .000001\n")
        else:
            path.write_text("SNP,CHROM,POS,IMF.GLM,SE\nx,1,10,.0002,.9\ny,1,12,.0003,.9\n")
        models.append(dict(trait="IMF", label=label, path=str(path), p_column=column))
        (done / (stage + ".done")).touch()
        (verify / (stage + ".json")).write_text(json.dumps(
            {"stage": stage, "pass": True, "association_files": [file_id(path)],
             "association_models": [{"path": str(path), "trait": "IMF", "label": label,
                                     "p_column": column}]}))
    params = tmp_path / "run.params.json"
    params.write_text(json.dumps({"significance_sources": models[:1]}))
    cmd = [sys.executable, GWAS, "--stage", "04_visualize", "--run-dir", tmp_path, "--summarize-results"]
    out = json.loads(execute(*cmd, ok=False).stdout)
    assert "sig.union" in out["incomplete_checks"]
    params.write_text(json.dumps({"significance_sources": models}))
    out = json.loads(execute(*cmd).stdout)["significance"]
    assert out["union_by_trait"] == {"IMF": 2}
    with (tmp_path / "out/significant_snps.tsv").open() as handle:
        rows = {r["snp"]: r for r in csv.DictReader(handle, delimiter="\t")}
    assert set(rows) == {"x", "y"} and rows["x"]["model_count"] == "2"
    assert json.loads(rows["y"]["significant_p_by_model"]) == {"GLM": .0003}
    assert out["models"][0]["top_snp"] == "x" and out["models"][1]["top_p"] == .0002

    # The program must reject a union made using the SE column in place of P.
    params.write_text(json.dumps({"significance_sources": [models[0], dict(models[1], p_column="SE")]}))
    execute(*cmd, ok=False)


def test_s5_verifies_original_gff_and_reports_peak_annotation(tmp_path):
    import gzip

    prefix = tmp_path / "ld"
    (tmp_path / "ld.svg").write_text("<svg></svg>")
    for suffix, body in [(".site.gz", "1\t20\n"), (".blocks.gz", "1\t19\t21\n")]:
        with gzip.open(str(prefix) + suffix, "wt") as handle:
            handle.write(body)
    gff = tmp_path / "source.gff"
    gff.write_text("1\tsrc\tgene\t1\t100\t.\t-\t.\tID=g;Name=LONG\n")
    assoc = tmp_path / "assoc.txt"
    assoc.write_text("chr rs ps p_wald\n1 peak 20 1e-10\n")
    cmd = [sys.executable, GWAS, "--stage", "05_ld_block", "--run-dir", tmp_path,
           "--gff", gff, "--region", "1:15-25", "--top-site", "peak",
           "--source", assoc, "--out-prefix", prefix]
    execute(*cmd)
    candidate = report(tmp_path, "05_ld_block")["candidate_genes"]
    assert candidate["at_peak"] == ["LONG"] and candidate["count"] == 1
    assoc.write_text("chr rs ps p_wald\n2 peak 20 1e-10\n")
    execute(*cmd, ok=False)


def test_gene_spanning_window_retained_and_unknown_contig_fails(tmp_path):
    assembly = tmp_path / "assembly.txt"
    assembly.write_text("# RefSeq assembly accession: GCF_1\n13\tassembled-molecule\t13\tChromosome\tGB.1\t=\tNC.1\tPrimary Assembly\t500\tchr13\n")
    gff = tmp_path / "input.gff"
    gff.write_text("""##gff-version 3
#!genome-build-accession NCBI_Assembly:GCF_1
##sequence-region NC.1 1 500
NC.1\tSource\tgene\t1\t400\t.\t+\t.\tID=gene-X;Name=LONG
NC.1\tSource\tmRNA\t220\t230\t.\t+\t.\tID=rna-X;Parent=gene-X
NC.1\tSource\tgene\t240\t300\t.\t+\t.\tID=gene-Y;Name=EDGE
NC.1\tSource\tgene\t241\t300\t.\t+\t.\tID=gene-Z;Name=OUTSIDE
""")
    rows = candidate_genes(gff, ("chr13", 200, 240), 225, assembly)
    assert [(g[5], g[-1]) for g in rows] == [("LONG", True), ("EDGE", False)]
    with pytest.raises(ValueError, match="无法定位"):
        candidate_genes(gff, ("12", 200, 240), 225, assembly)
    assembly.write_text(assembly.read_text().replace("GCF_1", "GCF_2"))
    with pytest.raises(ValueError, match="不匹配"):
        candidate_genes(gff, ("13", 200, 240), 225, assembly)


def test_hwe_decouples_no_call_and_direction(tmp_path):
    path = tmp_path / "geno.hwe"
    path.write_text("""CHR SNP TEST O(HET) E(HET) P
1 v1 ALL(NP) .03 .3 .0000001
1 v1 AFF .8 .3 .0000001
1 v2 ALL .8 .3 .0000001
2 v3 ALL NA NA NA
2 v4 ALL .4 .3 .1
""")
    stats = hwe_metrics(path, 1e-6)
    assert stats["overall"] == dict(records=4, tested=3, below=2, het_deficit=1, het_excess=1)
    assert stats["by_chromosome"]["2"]["tested"] == 1


def test_missing_related_pair_is_not_a_clean_report(tmp_path):
    file = tmp_path / "g.genome"
    file.write_text("FID1 IID1 FID2 IID2 PI_HAT\nF A F B 0.6\n")
    assert related_pairs(file, {("F", "A"), ("F", "B")})["flagged_pairs"][0]["pi_hat"] == .6
    with pytest.raises(ValueError, match="1/3"):
        related_pairs(file, {("F", sample) for sample in "ABC"})


def test_revalidated_stale_pca_does_not_pass_new_qc(tmp_path):
    vcf = fixture(tmp_path / "in.vcf")
    config(tmp_path, vcf)
    s0 = script(tmp_path, S0, vcf)
    qc = script(tmp_path, S05, vcf)
    execute("bash", s0)
    execute("bash", qc)
    data = report(tmp_path, S05)
    assert data["qc_diagnostics"]["before"]["hwe"]["overall"]["tested"] == 3
    assert len(data["qc_diagnostics"]["before"]["samples"]) == 5
    pca = tmp_path / "test.pca"
    (tmp_path / "test.pca.eigenvec").write_text("".join(f"S{i} S{i} 0.{i}\n" for i in range(1, 6)))
    (tmp_path / "test.pca.eigenval").write_text("2\n")
    genome = tmp_path / "related.genome"
    genome.write_text("FID1 IID1 FID2 IID2 PI_HAT\n" +
                      "".join(f"S{i} S{i} S{j} S{j} .01\n" for i in range(1, 6) for j in range(i+1, 6)))
    args = [sys.executable, GWAS, "--stage", "01_kinship_pca", "--run-dir", tmp_path,
            "--pca-prefix", pca, "--bfile", tmp_path / "geno.wy1.snp", "--relatedness", genome]
    execute(*args)
    execute("bash", s0)
    execute("bash", qc)
    execute(*args, ok=False)
    assert "analysis.freshness" in report(tmp_path, "01_kinship_pca")["incomplete_checks"]
