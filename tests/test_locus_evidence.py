import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/_shared"))
import functional_sources as sources
import locus_evidence as locus
from genotype_qc import file_id
from gwas_result_evidence import summarize_models, write_tsv


@pytest.fixture
def inputs(tmp_path):
    path = tmp_path / "signals.tsv"
    path.write_text("trait\tsnp\tchrom\tpos\tref\talt\nfat\tv1\tchr1\t100\tC\tT\nfat\tv2\t1\t500\tG\tA\n")
    gff = tmp_path / "genes.gff3"
    gff.write_text("#!genome-build Sscrofa11.1\n1\tref\tgene\t50\t100\t.\t-\t.\tID=gene:1;Name=A\n")
    ev = tmp_path / "records.tsv"
    ev.write_text("species\tassembly\tkind\tchrom\tstart\tend\tsource\trelease\trecord\tgene\tref\talt\ttissue\tdetail\n"
                  "sus_scrofa\tSscrofa11.1\teqtl\t1\t100\t100\tDB\tv1\tid1\tB\tC\tT\tmuscle\ttest\n"
                  "sus_scrofa\tSscrofa11.1\tqtl\t1\t50\t510\tDB\tv1\tid2\t\t\t\t\t\n")
    return path, dict(species="sus_scrofa", assembly="Sscrofa11.1", gff=str(gff), evidence=str(ev))


def test_local_evidence_no_network(inputs, monkeypatch):
    monkeypatch.setattr(sources, "fetch", lambda u: pytest.fail("network"))
    path, cfg = inputs
    report, responses = locus.build(path, cfg)
    inside, outside = report["sites"]
    assert not responses and inside["candidates"]["A"]["position"][0]["distance_bp"] == 0
    assert inside["candidates"]["B"]["priority"] == 1
    assert any("未限制" in g for g in inside["gaps"])
    assert not outside["candidates"] and outside["interval_qtl"]
    filtered, _ = locus.build(path, dict(cfg, tissue="liver"))
    assert list(filtered["sites"][0]["candidates"]) == ["A"]


def test_mismatched_allele_warns(inputs):
    path, cfg = inputs
    path.write_text(path.read_text().replace("C\tT", "T\tC"))
    report, _ = locus.build(path, cfg)
    assert "B" not in report["sites"][0]["candidates"]
    assert any("REF/ALT" in g for g in report["sites"][0]["gaps"])


@pytest.mark.parametrize("update", [{"species": "bos_taurus"}, {"assembly": "GRCh38"}, {"online": "false"},
                                    {"max_queries": -1}, {"flank_bp": -5}, {"onlien": True}])
def test_configuration_conflicts(inputs, update):
    path, cfg = inputs
    with pytest.raises(ValueError):
        locus.build(path, {**cfg, **update})


def test_vcf_recovery_is_unambiguous(inputs, tmp_path):
    path, cfg = inputs
    path.write_text("trait\tsnp\tchrom\tpos\nfat\tv1\t1\t100\n")
    vcf = tmp_path / "source.vcf"
    vcf.write_text("1\t100\t.\tC\tT\t.\tPASS\t.\n")
    cfg["vcf"] = str(vcf)
    assert locus.build(path, cfg)[0]["sites"][0]["alt"] == "T"
    vcf.write_text(vcf.read_text() + "1\t100\t.\tC\tA\t.\tPASS\t.\n")
    with pytest.raises(ValueError, match="不唯一"):
        locus.build(path, cfg)


def test_ref_conflict_no_flip(inputs, tmp_path):
    path, cfg = inputs
    vcf = tmp_path / "source.vcf"
    vcf.write_text("1\t100\tv1\tT\tC\t.\tPASS\t.\n")
    with pytest.raises(ValueError, match="REF/ALT"):
        locus.build(path, dict(cfg, vcf=str(vcf)))


def test_zero_signals(inputs, tmp_path):
    path, cfg = inputs
    path.write_text("trait\tsnp\tchrom\tpos\n")
    locus.run(path, cfg, [], tmp_path)
    assert not locus.verify(path, cfg, [], tmp_path)["sites"]
    assert len((tmp_path / "candidates.tsv").read_text().splitlines()) == 1


def test_replay_and_tamper(inputs, tmp_path, monkeypatch):
    path, cfg = inputs
    cfg.update(online=True, max_queries=2, tissue="muscle")
    def fetch(url):
        if "/info/assembly/" in url:
            return {"data": {"assembly_name": "Sscrofa11.1"}}
        if "/vep/" in url:
            return {"data": [dict(seq_region_name="1", start=100, end=100, allele_string="C/T",
                                  assembly_name="Sscrofa11.1", transcript_consequences=[])]}
        pytest.fail(url)
    monkeypatch.setattr(sources, "fetch", fetch)
    locus.run(path, cfg, [], tmp_path)
    monkeypatch.setattr(sources, "fetch", lambda u: pytest.fail("live replay"))
    assert locus.verify(path, cfg, [], tmp_path)["gaps"]
    (tmp_path / "report.md").write_text("fake")
    with pytest.raises(ValueError, match="report.md"):
        locus.verify(path, cfg, [], tmp_path)


def test_intergenic_vep_survives_offline_replay_without_gene(inputs, tmp_path, monkeypatch):
    path,cfg=inputs
    path.write_text("trait\tsnp\tchrom\tpos\tref\talt\nfat\tv2\t1\t500\tG\tA\n")
    cfg.update(online=True)
    def fetch(url):
        if "/info/assembly/" in url:
            return {"data":{"assembly_name":"Sscrofa11.1"}}
        assert "/vep/" in url
        return {"data":[dict(seq_region_name="1",start=500,end=500,allele_string="G/A",
            assembly_name="Sscrofa11.1",intergenic_consequences=[{"consequence_terms":["intergenic_variant"]}])]}
    monkeypatch.setattr(sources, "fetch", fetch)
    locus.run(path,cfg,[],tmp_path)
    monkeypatch.setattr(sources, "fetch", lambda url: pytest.fail("network on replay"))
    site=locus.verify(path,cfg,[],tmp_path)["sites"][0]
    assert not site["candidates"] and site["variant_terms"]==["intergenic_variant"]
    for name in ("report.md","candidates.tsv"):
        assert "intergenic_variant" in (tmp_path/name).read_text()


def test_retry_and_failed_service(inputs, monkeypatch):
    import httpx
    attempts = iter([httpx.Response(429, headers={"Retry-After": "1"}), httpx.Response(200, json={"ok": 1})])
    monkeypatch.setattr(httpx, "get", lambda *a, **k: next(attempts))
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    assert sources.fetch("unused") == {"attempts": 2, "data": {"ok": 1}}
    monkeypatch.setattr(sources, "fetch", lambda u: {"error": "HTTP 503"})
    report, _ = locus.build(inputs[0], dict(inputs[1], online=True))
    assert any("503" in g for g in report["gaps"])


def test_coordinate_only_remote_fallback_never_calls_vep(tmp_path, monkeypatch):
    path = tmp_path / "positions.tsv"
    path.write_text("trait\tsnp\tchrom\tpos\ntrait\trs334\t11\t5227002\n")
    def mocked(url):
        if "/info/assembly/" in url:
            return {"data": dict(assembly_name="GRCh38.p14", default_coord_system_version="GRCh38")}
        if "/overlap/" in url:
            return {"data": [dict(id="HBB", start=5225464, end=5227071, seq_region_name="11", strand=-1,
                                  assembly_name="GRCh38", feature_type="gene")]}
        if "uniprot" in url:
            return {"data": {"results": []}}
        pytest.fail(url)
    monkeypatch.setattr(sources, "fetch", mocked)
    report, _ = locus.build(path, dict(species="homo_sapiens", assembly="GRCh38", online=True))
    match = report["sites"][0]["candidates"]["HBB"]
    assert match["support"] == "position" and not match["transcripts"]


@pytest.mark.parametrize("assembly,allele", [("GRCh37", "T/A"), ("GRCh38", "A/T")])
def test_vep_wrong_build_or_alleles(monkeypatch, assembly, allele):
    def mocked(url):
        if "/info/assembly/" in url:
            return {"data": {"assembly_name": assembly}}
        return {"data": [dict(assembly_name=assembly, seq_region_name="11", start=5227002,
                              end=5227002, allele_string=allele)]}
    monkeypatch.setattr(sources, "fetch", mocked)
    api = sources.Sources(dict(species="homo_sapiens", assembly="GRCh38", online=True))
    with pytest.raises(ValueError):
        api.consequences(dict(chrom="11", pos=5227002, ref="T", alt="A"))


def test_multiple_traits_must_not_share_literature_query(inputs):
    path, cfg = inputs
    path.write_text(path.read_text().replace("fat\tv2", "height\tv2"))
    with pytest.raises(ValueError, match="多个性状"):
        locus.build(path, dict(cfg, online=True, literature_term="fat"))


def test_literature_fallback_keeps_species_and_scope(monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    calls = []
    def mocked(url):
        if "uniprot" in url:
            return {"data": {"results": []}}
        query = parse_qs(urlsplit(url).query)["query"][0]
        calls.append(query)
        hits = [] if "rs81219178" in query else [{"id": "10656927", "source": "MED"}]
        return {"data": {"resultList": {"result": hits}}}
    monkeypatch.setattr(sources, "fetch", mocked)
    api = sources.Sources(dict(species="sus_scrofa", assembly="Sscrofa11.1", online=True,
                               literature_term="feed intake"))
    ev = api.gene("MC4R", "rs81219178")
    assert len(calls) == 2 and all('"pig"' in q and '"sus scrofa"' in q for q in calls)
    assert "rs81219178" in calls[0] and "rs81219178" not in calls[1]
    assert ev["literature_leads"][0]["scope"] == "gene"


def test_summary_requires_protein_and_transcript():
    ev = dict(priority=1, uniprot=[{"accession": "O97504"}],
              transcripts=[dict(impact="MODERATE", transcript_id="ENSSSCT00000091644")])
    report = dict(sites=[dict(snp="rs81219178", candidates={"MC4R": ev})])
    with pytest.raises(ValueError, match="O97504"):
        locus.check_summary(report, "rs81219178 MC4R D298N")
    locus.check_summary(report, "rs81219178 MC4R ENSSSCT00000091644 O97504 D298N")


def test_s4_to_s6_verifier_and_resume(tmp_path):
    # Stage reports are fixtures; both the significance union and S6 are computed for real.
    root = tmp_path
    for folder in [".verify", ".done", "out"]:
        (root / folder).mkdir()
    assoc = root / "assoc.txt"
    assoc.write_text("chr rs ps p_wald\n1 v1 100 0.001\n1 v2 500 0.7\n")
    specs = [dict(path=str(assoc), trait="fat", label="GEMMA")]
    params = dict(significance_sources=specs, annotation=dict(species="sus_scrofa", assembly="Sscrofa11.1"))
    (root / "run.params.json").write_text(json.dumps(params))
    models, rows = summarize_models(specs, file_id)
    sig = root / "out/significant_snps.tsv"
    write_tsv(sig, ("trait", "snp", "chrom", "pos", "model_count", "significant_p_by_model"), rows)
    for stage, extra in [("02_gemma", dict(association_files=[file_id(assoc)])),
                         ("04_visualize", dict(significance=dict(models=models, specifications=specs, tsv=file_id(sig))))]:
        report = {"stage": stage, "pass": True, "status": "PASS", "checks": [{"passed": True}], **extra}
        (root / ".verify" / (stage + ".json")).write_text(json.dumps(report))
        (root / ".done" / (stage + ".done")).touch()
    cli = ROOT / "skills/gwas-functional-annotation/scripts/annotate.py"
    subprocess.run([sys.executable, cli, "--run-dir", root], check=True)
    cmd = [sys.executable, ROOT / "skills/gwas-pipeline/scripts/gwas_verify.py",
           "--stage", locus.STAGE, "--run-dir", root]
    subprocess.run(cmd, check=True)
    subprocess.run(cmd + ["--resume-genotypes"], check=True)
    sig.write_text("forged")
    assert subprocess.run(cmd + ["--resume-genotypes"]).returncode
    assert subprocess.run(cmd).returncode
