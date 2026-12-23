"""Bounded, read-only public lookups. Replay uses frozen responses, never the network."""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

from gwas_result_evidence import chromosome

TAXA = {
    "homo_sapiens": 9606, "mus_musculus": 10090, "sus_scrofa": 9823,
    "bos_taurus": 9913, "gallus_gallus": 9031, "ovis_aries": 9940,
    "capra_hircus": 9925, "equus_caballus": 9796, "danio_rerio": 7955,
    "zea_mays": 4577, "oryza_sativa": 4530, "arabidopsis_thaliana": 3702,
    "triticum_aestivum": 4565, "glycine_max": 3847,
}
ENSEMBL = "https://rest.ensembl.org"
SPECIES_TERMS = {
    "sus_scrofa": ("pig", "pigs", "porcine", "swine"), "mus_musculus": ("mouse", "mice", "murine"),
    "bos_taurus": ("cattle", "bovine", "cow"), "homo_sapiens": ("human", "humans", "patients"),
    "gallus_gallus": ("chicken", "chickens"), "ovis_aries": ("sheep", "ovine"),
    "capra_hircus": ("goat", "goats"), "equus_caballus": ("horse", "equine"),
    "danio_rerio": ("zebrafish",), "zea_mays": ("maize", "corn"), "oryza_sativa": ("rice",),
    "arabidopsis_thaliana": ("Arabidopsis",), "triticum_aestivum": ("wheat",), "glycine_max": ("soybean",),
}


def fetch(url):
    import httpx
    for attempt in range(3):
        try:
            response = httpx.get(url, timeout=12, headers={"Accept": "application/json"})
            if response.status_code == 200:
                return {"data": response.json(), "attempts": attempt + 1}
            delay = response.headers.get("Retry-After", "1")
            issue = "HTTP " + str(response.status_code)
            if response.status_code not in (429, 500, 502, 503, 504) or not delay.isdigit() or int(delay) > 10:
                break
        except (httpx.TransportError, ValueError) as exc:
            issue, delay = type(exc).__name__, "1"
        if attempt < 2:
            time.sleep(max(2 ** attempt, int(delay)))
    return {"error": issue, "attempts": attempt + 1}


class Sources:
    def __init__(self, config, replay=None):
        self.species = config["species"]
        self.assembly = config["assembly"]
        self.limit = config.get("max_queries", 40)
        self.term = config.get("literature_term")
        self.online = config.get("online", False)
        if type(self.online) is not bool or type(self.limit) is not int or not 1 <= self.limit <= 500:
            raise ValueError("online 必须是布尔值，max_queries 应为 1–500 的整数")
        if self.online and self.species not in TAXA:
            raise ValueError("未登记该物种的 taxon ID，请使用本地证据")
        if self.term is not None and not re.fullmatch(r"[\w .-]{1,80}", self.term):
            raise ValueError("literature_term 只接受公开性状关键词")
        self.replay = replay
        self.responses = {}
        self.gaps = set()

    def query(self, service, route, params):
        url = route + "?" + urlencode(params, quote_via=quote, safe=",")
        if url not in self.responses:
            if len(self.responses) >= self.limit:
                self.gaps.add(service + " 查询预算已用尽")
                return None
            if self.replay is None:
                record = fetch(url)
                record["retrieved_utc"] = datetime.now(timezone.utc).isoformat()
            else:
                if url not in self.replay:
                    raise ValueError("缺少原始查询快照 " + service)
                record = self.replay[url]
            self.responses[url] = record
        result = self.responses[url]
        if "error" in result:
            self.gaps.add(service + " 不可用，" + result["error"])
            return None
        return result["data"]

    def assembly_info(self):
        info = self.query("Ensembl assembly", f"{ENSEMBL}/info/assembly/{self.species}",
                          {"content-type": "application/json"})
        if info is not None and self.assembly not in (info.get("assembly_name"), info.get("default_coord_system_version")):
            raise ValueError(f"Ensembl 组装 {info.get('assembly_name')} 与 {self.assembly} 不符，禁用在线或匹配版本")
        return info

    def overlap(self, locus, flank):
        """Fallback for coordinate-only input. No allele consequences are inferred here."""
        if not self.online:
            return []
        info = self.assembly_info()
        if info is None:
            return []
        chrom, pos = locus["chrom"], locus["pos"]
        lo, hi = max(1, pos - flank), pos + flank
        if hi - lo >= 5_000_000:
            self.gaps.add("Ensembl 区间过大，请改用本地 GFF")
            return []
        url = f"{ENSEMBL}/overlap/region/{self.species}/{chrom}:{lo}-{hi}"
        rows = self.query("Ensembl overlap", url, {"feature": "gene", "content-type": "application/json"})
        for row in rows or []:
            if (row["assembly_name"] != info.get("default_coord_system_version", self.assembly)
                    or chromosome(row["seq_region_name"]) != chrom or row["feature_type"] != "gene"
                    or not 0 < row["start"] <= row["end"] or row["start"] > hi or row["end"] < lo):
                raise ValueError("Ensembl 基因区间返回值与请求不匹配")
        return rows or []

    def consequences(self, locus):
        """Only biallelic SNVs with a known forward reference can be queried."""
        chrom, pos, ref, alt = (locus[k] for k in ("chrom", "pos", "ref", "alt"))
        if not self.online or not ref or not alt:
            return []
        if not re.fullmatch("[ACGT]", ref) or not re.fullmatch("[ACGT]", alt):
            self.gaps.add("非双等位 SNV 请使用本地标准化注释")
            return []
        info = self.assembly_info()
        if info is None:
            return []
        region = f"{chrom}:{pos}-{pos}:1"
        rows = self.query("Ensembl VEP", f"{ENSEMBL}/vep/{self.species}/region/{region}/{alt}",
                          {"content-type": "application/json"})
        if rows is None:
            return []
        if not rows:
            self.gaps.add("VEP 未返回记录")
            return []
        if len(rows) != 1:
            raise ValueError("VEP 结果不唯一")
        row = rows[0]
        if (row["assembly_name"] != info.get("default_coord_system_version", self.assembly)
                or chromosome(row["seq_region_name"]) != chrom
                or row["start"] != pos or row["end"] != pos or row["allele_string"] != f"{ref}/{alt}"):
            raise ValueError("VEP 坐标或 REF/ALT 冲突，回查同一组装的 VCF，禁止自行翻转")
        # An intergenic prediction is a successful VEP result without a gene.
        return [*row.get("transcript_consequences", []), *row.get("intergenic_consequences", [])]

    def gene(self, symbol, variant=""):
        result = {}
        if not self.online or not re.fullmatch(r"[\w.-]{1,64}", symbol):
            return result
        taxon = TAXA[self.species]
        query = f"gene_exact:{symbol} AND organism_id:{taxon} AND reviewed:true"
        proteins = self.query("UniProt", "https://rest.uniprot.org/uniprotkb/search",
                              dict(query=query, format="json", size=2,
                                   fields="accession,gene_names,organism_id,cc_function,go"))
        if proteins is not None:
            hits = [p for p in proteins["results"] if p["organism"]["taxonId"] == taxon and
                    any(g.get("geneName", {}).get("value", "").casefold() == symbol.casefold()
                        for g in p.get("genes", []))]
            result["uniprot"] = []
            for p in hits:
                functions = [t["value"] for c in p.get("comments", []) if c["commentType"] == "FUNCTION"
                             for t in c.get("texts", [])]
                go = [x["id"] for x in p.get("uniProtKBCrossReferences", []) if x["database"] == "GO"]
                result["uniprot"].append(dict(accession=p["primaryAccession"], functions=functions, go=go))
        if self.term and not re.fullmatch(r"ENS[A-Z]*G\d+", symbol):
            names = (self.species.replace("_", " "), *SPECIES_TERMS[self.species])
            species = " OR ".join(f'TITLE_ABS:"{s}"' for s in names)
            base = f'TITLE_ABS:"{symbol}" AND TITLE_ABS:"{self.term}" AND ({species})'
            queries = [("gene", base)]
            if re.fullmatch(r"rs[0-9]{1,15}", variant):
                queries.insert(0, ("variant", base + f' AND TITLE_ABS:"{variant}"'))
            for scope, q in queries:
                pmc = self.query("Europe PMC", "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                                 dict(query=q, format="json", pageSize=3))
                if pmc is None:
                    break
                records = pmc["resultList"]["result"]
                result["literature_leads"] = [
                    dict({k: p[k] for k in ("id", "source", "pmid", "doi", "title", "pubYear") if k in p},
                         scope=scope) for p in records]
                if records:
                    break
        return result
