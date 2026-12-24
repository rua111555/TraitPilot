"""Cross-species enrichment, typed evidence, replay, and local individual trace."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/_shared"))
sys.path.insert(0, str(ROOT / "skills/gwas-pipeline/scripts"))
import biological_review as review
import gene_sets
import gene_lookup
from lead_audit import audit


def setup_library(root):
    gmt = root / "go.gmt"
    gmt.write_text("#species=zea_mays\nP1\tplant process\tA\tB\tC\nP2\tother\tD\tE\tF\n")
    bg = root / "bg"
    bg.write_text("#species=zea_mays\nA\nB\nC\nD\nE\nF\n" + "\n".join("z" + str(n) for n in range(94)))
    return dict(gmt=str(gmt), background=str(bg))


def test_all_terms_bh_and_ld(tmp_path):
    cfg = setup_library(tmp_path)
    genes = ["A", "B", "A", "C"]
    r = gene_sets.analyze("zea_mays", genes, cfg)
    assert r["tests"] == 2 and len(r["terms"]) == 1
    term = r["terms"][0]
    assert term["q"] == pytest.approx(2 / (100 * 99 * 98 / 6))
    assert gene_sets.analyze("zea_mays", genes, cfg, dict(A=["x"], B=["x"], C=["x"]))["status"] == "skipped"
    loci = dict(A=["x"], B=["y"], C=["z"])
    assert gene_sets.analyze("zea_mays", genes, cfg, loci)["terms"][0]["leads"] == ["x", "y", "z"]
    assert gene_sets.analyze("zea_mays", genes, {"gmt": cfg["gmt"]}, loci)["status"] == "skipped"
    with pytest.raises(ValueError):
        gene_sets.analyze("zea_mays", ["A", "B", "wrong"], cfg)
    with pytest.raises(ValueError):
        gene_sets.analyze("mus_musculus", genes, cfg)


def test_cluster_tied_to_a_single_lead_rejected(tmp_path):
    cfg = setup_library(tmp_path)
    groups = dict(A=["a"], B=["a"], C=["a"], D=["d"], E=["e"])
    result = gene_sets.analyze("zea_mays", groups, cfg, groups)
    assert not any(t["id"] == "P1" for t in result["terms"])


def test_gene_cli_replay_and_tamper(tmp_path):
    cfg = setup_library(tmp_path)
    path = tmp_path / "opts.json"
    path.write_text(json.dumps(dict(**cfg, species="zea_mays")))
    genes = tmp_path / "genes"
    genes.write_text("A B C")
    args = [
        sys.executable,
        ROOT / "skills/gwas-gene-set-analysis/scripts/analyze.py",
        "--genes",
        genes,
        "--config",
        path,
        "--out-dir",
        tmp_path / "out",
    ]
    subprocess.run(args, check=True)
    subprocess.run(args + ["--verify-only"], check=True)
    (tmp_path / "out/report.md").write_text("unsupported")
    assert subprocess.run(args + ["--verify-only"]).returncode != 0


def test_taxon_failure_no_network_on_replay(monkeypatch):
    import httpx

    monkeypatch.setattr(httpx, "request", lambda *a, **kw: pytest.fail("unexpected network"))
    snapshot = [dict(route="util/organisms_list/", body=None, error="HTTP 429")]
    result = gene_sets.analyze("zea_mays", list("abc"), dict(online=True), replay=snapshot)
    assert result["status"] == "unavailable" and not result["terms"]
    with pytest.raises(ValueError):
        gene_sets.analyze("zea_mays", list("abc"), dict(online=True), replay=[])
    assert gene_sets.analyze("zea_mays", list("abc"), {})["status"] == "skipped"


def test_multiple_breeds_require_unique_assembly():
    data = [dict(scientific_name="Other plant", version=v, id=k) for v, k in [("a", "p1"), ("b", "p2")]]
    snapshots = [dict(route="util/organisms_list/", body=None, response=data)]
    assert (
        gene_sets.analyze("other_plant", list("ABC"), {"online": True}, replay=snapshots)["status"]
        == "unavailable"
    )
    response = {
        "meta": {
            "query_metadata": {
                "organism": "p2",
                "queries": {"query_1": list("ABC")},
                "significance_threshold_method": "fdr",
            },
            "genes_metadata": dict(
                failed=[],
                ambiguous={},
                query=dict(query_1=dict(mapping={x: [x] for x in "ABC"}, ensgs=list("ABC"))),
            ),
        },
        "result": [
            dict(
                source="REAC",
                p_value=0.001,
                intersections=[["REAC"], [], ["REAC"]],
                native="r:1",
                name="p",
                term_size=7,
                intersection_size=2,
                significant=True,
            )
        ],
    }
    snapshots.append(
        dict(
            route="gost/profile/",
            body=dict(
                organism="p2",
                query=list("ABC"),
                sources=gene_sets.SOURCES,
                significance_threshold_method="fdr",
                user_threshold=0.05,
                no_evidences=False,
            ),
            response=response,
        )
    )
    result = gene_sets.analyze("other_plant", list("ABC"), {"online": True}, assembly="b", replay=snapshots)
    assert result["terms"][0]["genes"] == ["A", "C"]
    response["meta"]["query_metadata"]["organism"] = "p1"
    with pytest.raises(ValueError):
        gene_sets.analyze("other_plant", list("ABC"), {"online": True}, assembly="b", replay=snapshots)


def test_claim_types_and_conflicts(tmp_path):
    candidate = dict(
        position=[dict(id="g", start=70, end=80, distance_bp=5)],
        molecular=[],
        transcripts=[],
        priority=3,
        literature_leads=[dict(pmid="1234")],
    )
    s = dict(trait="height", chrom="1", snp="v", candidates={"A": candidate})
    claims = tmp_path / "claims"
    claims.write_text(
        "trait\tsnp\tgene\tkind\tvalue\ttext\nheight\tv\tA\twithin\t\tmade up\n"
        "height\tv\tA\tcausal\t\tA raises height\nheight\tv\tA\tgo\tGO:1\tjunk\n"
        "height\tv\tA\tfunction\ttransport\tmade up\n"
    )
    facts = tmp_path / "facts"
    facts.write_text(
        "species\tgene\tkind\tvalue\tdecision\tsource\trelease\trecord\n"
        "zea_mays\tA\tgo\tGO:1\trefuted\tC\t1\ta\nzea_mays\tA\tgo\tGO:1\tsupported\tD\t2\tb\n"
        "zea_mays\tA\tfunction\ttransport\tsupported\tT\t1\tc\n"
    )
    cfg = dict(facts=str(facts), claims=str(claims))
    r = review.review("zea_mays", "v1", "height", [dict(sites=[s], gaps=[])], {}, [], cfg)
    decisions = {v["kind"]: v["status"] for v in r["claims"]}
    assert decisions == dict(
        near="supported",
        within="refuted",
        go="conflict",
        function="supported",
        causal="insufficient",
        trait="insufficient",
    )
    assert "made up" not in review.render([r])
    assert all(row["refs"] for row in r["claims"] if row["status"] == "supported")
    with pytest.raises(ValueError):
        review.review("other_plant", "v1", "height", [dict(sites=[s], gaps=[])], {}, [], cfg)


def test_targeted_gene_retrieval_and_replay(monkeypatch):
    def fake(url):
        if "esearch" in url:
            return dict(data=dict(esearchresult=dict(idlist=["7"])))
        return dict(
            data={"result": {"7": dict(organism=dict(taxid=10090), name="Abc", uid="7", summary="info")}}
        )

    monkeypatch.setattr("functional_sources.fetch", fake)
    monkeypatch.setattr("gene_lookup.time.sleep", lambda n: None)
    sites = [dict(candidates={"Abc": dict(priority=2)})]
    args = ("mus_musculus", "v1", sites, dict(gene_online=True, literature_term="weight"))
    records, snaps, gaps = gene_lookup.retrieve(*args)
    assert records["Abc"]["summary"] == "info" and records["Abc"]["pmids"] == ["7"]
    assert len(snaps) == 3 and not gaps
    monkeypatch.setattr("functional_sources.fetch", lambda u: pytest.fail("unexpected request"))
    assert records == gene_lookup.retrieve(*args, replay=snaps)[0]
    assert gene_lookup.retrieve(*args[:3], {}) == ({}, {}, [])
    with pytest.raises(ValueError):
        gene_lookup.retrieve("homo_sapiens", *args[1:], replay=snaps)


def test_local_calls_aligned_by_id(tmp_path):
    prefix = tmp_path / "x"
    prefix.with_suffix(".fam").write_text("".join(f"F 0{i} 0 0 0 -9\n" for i in range(1, 5)))
    prefix.with_suffix(".bim").write_text("2 v 0 11 A G\n")
    prefix.with_suffix(".bed").write_bytes(b"\x6c\x1b\x01" + bytes([3 + 2 * 4 + 0 * 16 + 1 * 64]))
    pheno = tmp_path / "pheno"
    pheno.write_text("FID IID size\nF 03 6\nF 01 1\nF 04 2\nF 02 3\n")
    vcf = tmp_path / "calls"
    vcf.write_text(
        "##assembly=ref\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t04\t03\t02\t01\n"
        "chr2\t11\t.\tG\tA\t.\tPASS\t.\tGT:DP:GQ\t./.:.:.\t1|1:2:6\t0/1:9:30\t0/0:9:39\n"
    )
    trace = tmp_path / "trace"
    trace.write_text("FID\tIID\timage\nF\t03\tpic.jpg\n")
    args = (prefix, pheno, "size", [dict(snp="v", chrom="2", pos=11)], "ref", vcf, trace)
    row = audit(*args)[0]
    assert row["checked_calls"] == 4 and row["missing"] == 1 and row["discordant"] == 0
    assert row["low_quality"] == 1 and row["groups"]["A/A"]["mean"] == 6
    assert next(x for x in row["selected"] if x["iid"] == "03")["trace"]["image"] == "pic.jpg"
    vcf.write_text(vcf.read_text().replace("1|1:2", "1|0:2"))
    assert audit(*args)[0]["discordant"] == 1
    with pytest.raises(ValueError):
        audit(*args[:4], "wrong", vcf)
