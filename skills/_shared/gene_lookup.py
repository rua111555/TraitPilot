"""Optional targeted NCBI fallback for missing gene functions and literature leads."""

from __future__ import annotations

import re
import time
from functional_sources import Sources, TAXA, SPECIES_TERMS

BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def retrieve(species, assembly, sites, cfg, replay=None):
    if not cfg.get("gene_online"):
        if replay:
            raise ValueError("未授权的 NCBI 快照")
        return {}, {}, []
    if species not in TAXA:
        return {}, {}, ["NCBI 未登记目标物种，需用同物种离线证据"]
    source = Sources(
        dict(
            species=species,
            assembly=assembly,
            online=True,
            literature_term=cfg.get("literature_term"),
            max_queries=cfg.get("max_queries", 12),
        ),
        replay,
    )
    records = {}

    def query(endpoint, db, **kwargs):
        if replay is None and source.responses and len(source.responses) < source.limit:
            time.sleep(0.36)
        return source.query("NCBI " + db, BASE + endpoint + ".fcgi", dict(db=db, retmode="json", **kwargs))

    def search(db, term):
        data = query("esearch", db, term=term, retmax=3)
        if data is None:
            return None
        if "esearchresult" not in data:
            raise ValueError("NCBI 检索响应异常")
        return data["esearchresult"]["idlist"]

    events = sorted(
        [(ev["priority"], gene, ev) for s in sites for gene, ev in s["candidates"].items()],
        key=lambda v: v[:2],
    )
    for _, gene, ev in events:
        if gene in records or not re.fullmatch(r"[\w.-]{1,64}", gene):
            continue
        item = records[gene] = {}
        if not any(p["functions"] for p in ev.get("uniprot", [])):
            ids = search("gene", f'"{gene}"[sym] AND {TAXA[species]}[Taxonomy ID]')
            item["gene_status"] = "unavailable" if ids is None else "unresolved"
            if ids and len(ids) == 1:
                data = query("esummary", "gene", id=ids[0])
                if data is None:
                    item["gene_status"] = "unavailable"
                else:
                    r = data["result"][ids[0]]
                    if (
                        str(r["organism"]["taxid"]) == str(TAXA[species])
                        and r["name"] == gene
                        and r["uid"] == ids[0]
                        and r.get("summary")
                    ):
                        item.update(gene_id=ids[0], summary=r["summary"], gene_status="matched")
        if source.term and not ev.get("literature_leads"):
            aliases = (species.replace("_", " "), *SPECIES_TERMS.get(species, ()))
            taxon = " OR ".join(f'"{x}"[Title/Abstract]' for x in aliases)
            term = f'"{gene}"[Title/Abstract] AND "{source.term}"[Title/Abstract] AND ({taxon})'
            item["pmids"] = search("pubmed", term)
    if replay is not None and set(replay) != set(source.responses):
        raise ValueError("NCBI 查询快照与候选基因不一致")
    return records, source.responses, sorted(source.gaps)
