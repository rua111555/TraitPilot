"""Overrepresentation analysis with a species-specific background and frozen remote responses."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import re

BASE = "https://biit.cs.ut.ee/gprofiler/api/"
SOURCES = ["GO:BP", "GO:MF", "GO:CC", "REAC", "KEGG", "WP"]


def symbols(values):
    result = set()
    for value in values:
        if not isinstance(value, str) or not re.fullmatch(r"[\w.:+()-]{1,100}", value):
            raise ValueError(f"无效基因标识 {value!r}")
        result.add(value)
    return result


def read_species(path, species):
    with Path(path).open(encoding="utf-8-sig") as stream:
        if stream.readline().strip() != "#species=" + species:
            raise ValueError("基因集库或背景首行必须为 #species=" + species)
        for line in stream:
            if line.strip() and not line.startswith("#"):
                yield line.rstrip("\r\n")


class Library:
    """One-sided Fisher exact test. The BH family includes terms with zero overlap."""

    def __init__(self, rows, background=None):
        self.terms = {}
        for ident, name, genes in rows:
            if not ident or not name or ident in self.terms:
                raise ValueError("通路 ID 缺失、重复或缺名称")
            self.terms[ident] = (name, symbols(genes))
        if not self.terms:
            raise ValueError("基因集库为空")
        self.background = (
            set().union(*(g for _, g in self.terms.values())) if background is None else symbols(background)
        )
        if not self.background:
            raise ValueError("背景为空")
        self.index = defaultdict(list)
        self.sizes = {}
        for ident, (_, genes) in self.terms.items():
            members = genes & self.background
            if members:
                self.sizes[ident] = len(members)
                for gene in members:
                    self.index[gene].append(ident)
        if not self.sizes:
            raise ValueError("库和背景无重叠，请检查物种和标识类型")

    @classmethod
    def from_file(cls, path, species, background=None):
        def rows():
            for line in read_species(path, species):
                ident, name, *members = line.split("\t")
                if not members:
                    raise ValueError("GMT 缺基因列")
                yield ident, name, members

        return cls(rows(), background)

    def test(self, genes):
        from scipy.stats import hypergeom

        selected = symbols(genes) & self.background
        hits = defaultdict(list)
        for gene in sorted(selected):
            for ident in self.index.get(gene, ()):
                hits[ident].append(gene)
        if not hits:
            return []
        p = hypergeom.sf(
            [len(g) - 1 for g in hits.values()],
            len(self.background),
            [self.sizes[t] for t in hits],
            len(selected),
        )
        rows = [
            dict(
                id=t,
                name=self.terms[t][0],
                genes=hits[t],
                size=self.sizes[t],
                overlap=len(hits[t]),
                p=float(value),
            )
            for t, value in zip(hits, p)
        ]
        rows.sort(key=lambda r: (r["p"], r["id"]))
        q = 1.0
        for i in range(len(rows), 0, -1):
            row = rows[i - 1]
            q = min(q, row["p"] * len(self.sizes) / i)
            row["q"] = q
        return rows


def remote(species, query, background, snapshots, replay, assembly):
    """Resolve the taxon from the provider. Never infer it from capitalization or default to human."""
    import httpx

    def request(route, payload=None):
        key = (route, payload)
        if replay is not None:
            if len(snapshots) >= len(replay):
                raise ValueError("缺少富集查询快照")
            record = replay[len(snapshots)]
            if (record["route"], record["body"]) != key:
                raise ValueError("富集请求与快照不一致")
        else:
            record = dict(route=route, body=payload, utc=datetime.now(timezone.utc).isoformat())
            try:
                res = httpx.request("POST" if payload else "GET", BASE + route, json=payload, timeout=35)
                res.raise_for_status()
                record["response"] = res.json()
            except (httpx.HTTPError, ValueError) as exc:
                record["error"] = type(exc).__name__
                if isinstance(exc, httpx.HTTPStatusError):
                    record["error"] += " " + str(exc.response.status_code)
        snapshots.append(record)
        if "error" in record:
            raise ConnectionError(record["error"])
        return record["response"]

    taxa = request("util/organisms_list/")
    records = [r for r in taxa if r.get("scientific_name", "").lower().replace(" ", "_") == species]
    matches = {r["id"] for r in records}
    if len(matches) > 1 and assembly:
        matches = {r["id"] for r in records if r["version"] == assembly}
    if len(matches) != 1:
        raise ConnectionError("g:Profiler 无唯一匹配物种，请使用同物种离线 GMT")
    body = dict(
        organism=matches.pop(),
        query=sorted(query),
        sources=SOURCES,
        significance_threshold_method="fdr",
        user_threshold=0.05,
        no_evidences=False,
    )
    if background is not None:
        body.update(background=sorted(background), domain_scope="custom")
    response = request("gost/profile/", body)
    meta = response["meta"]
    md = meta["query_metadata"]
    if (
        md["organism"] != body["organism"]
        or md["queries"] != {"query_1": body["query"]}
        or md["significance_threshold_method"] != "fdr"
        or (background is not None and md["domain_scope"] != "custom")
    ):
        raise ValueError("富集响应物种、背景、FDR 或基因集与请求不符")
    gene_meta = meta["genes_metadata"]
    mapping = gene_meta["query"]["query_1"]
    reverse = defaultdict(list)
    for symbol, ids in mapping["mapping"].items():
        if symbol in query and len(ids) == 1:
            reverse[ids[0]].append(symbol)
    terms = []
    for row in response["result"]:
        if row["source"] not in SOURCES or not 0 <= row["p_value"] <= 1:
            raise ValueError("富集来源或校正值不符")
        # Evidence vectors index mapped Ensembl IDs, not raw input names.
        evidence = row["intersections"]
        if len(evidence) != len(mapping["ensgs"]):
            raise ValueError("富集交集长度与映射不符")
        members = sorted(
            reverse[x][0] for x, ev in zip(mapping["ensgs"], evidence) if ev and len(reverse[x]) == 1
        )
        if row["significant"]:
            terms.append(
                dict(
                    id=row["native"],
                    name=row["name"],
                    genes=members,
                    size=row["term_size"],
                    overlap=row["intersection_size"],
                    q=row["p_value"],
                )
            )
    return dict(
        terms=terms,
        version=meta.get("version"),
        failed=gene_meta["failed"],
        ambiguous=list(gene_meta["ambiguous"]),
        mapped=len(mapping["ensgs"]),
    )


def analyze(species, genes, config, loci=None, replay=None, assembly=None):
    """GWAS callers always pass gene -> LD lead(s). None is reserved for independent gene lists."""
    if not re.fullmatch("[a-z][a-z0-9_]+", species):
        raise ValueError("请明确物种拉丁名")
    if loci is None:
        query = symbols(genes)
        unmapped = []
    else:
        # A GFF feature may have a display name rather than a gene identifier.
        # Do not let it block the association stage or send it to a public API.
        query, unmapped = set(), []
        for name in sorted(genes):
            try:
                query.update(symbols([name]))
            except ValueError:
                unmapped.append(name)
    snapshots = []
    report = dict(species=species, query=sorted(query), terms=[], status="skipped", responses=snapshots)
    if unmapped:
        report["invalid_identifiers"] = unmapped
    background = None
    if config.get("background"):
        background = symbols(read_species(config["background"], species))
        if not background or not query <= background:
            raise ValueError("背景为空或未覆盖全部候选基因")
        report["background_size"] = len(background)
    if loci is not None:
        report["ld_groups"] = len({lead for g in query for lead in loci[g]})
        report["scope"] = "探索性过度代表分析，LD 分组不能校正基因长度、标记密度或证明因果"
    if len(query) < 3:
        report["reason"] = "少于三个不同基因"
    elif loci is not None and report["ld_groups"] < 3:
        report["reason"] = "不足三个 LD 分组或未提供 LD 归组"
    elif loci is not None and background is None:
        report["reason"] = "缺少本次可检验基因背景"
    elif config.get("gmt"):
        lib = Library.from_file(config["gmt"], species, background)
        rows = lib.test(query)
        report.update(
            source="local",
            background_size=len(lib.background),
            tests=len(lib.sizes),
            mapped=len(query.intersection(lib.index)),
            failed=sorted(query - lib.index.keys()),
            terms=[r for r in rows if r["q"] <= 0.05],
            status="tested",
        )
    elif config.get("online") is True:
        try:
            report.update(remote(species, query, background, snapshots, replay, assembly))
            report.update(source="g:Profiler", status="tested")
        except ConnectionError as exc:
            report.update(status="unavailable", reason=str(exc))
    else:
        report["reason"] = "未配置同物种 GMT 或未授权公开富集查询"
    if replay is not None and replay != snapshots:
        raise ValueError("富集快照不完整或多余")
    if report["status"] == "tested":
        selected = []
        for row in report["terms"]:
            if loci is not None:
                row["leads"] = sorted({s for gene in row["genes"] for s in loci[gene]})
                if len(row["leads"]) < 2:
                    continue
            if len(row["genes"]) >= 2 and row["q"] <= 0.05:
                selected.append(row)
        report["terms"] = sorted(selected, key=lambda r: (r["q"], r["id"]))
        if report["mapped"] < 3:
            report.update(status="skipped", terms=[], reason="可映射基因少于三个")
    return report
