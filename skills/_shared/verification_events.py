"""Project verifier checks onto fixed, non-identifying learning categories."""

_CHECKS = {
    "locus.evidence": "locus", "breeding.validation": "breeding",
    "analysis.plan": "design", "analysis.comparison": "comparison", "analysis.sample_count": "cohort",
    "covariates.imputed": "imputation", "out.alignment": "cohort", "analysis.freshness": "provenance",
    "samples.cohort": "cohort", "samples_vs_vcf": "cohort", "cohort_sample_set": "cohort",
    "match.low": "cohort", "match.none": "cohort", "unmatched.geno": "cohort", "unmatched.pheno": "cohort",
    "out.expected_samples": "cohort", "samples_subset": "cohort", "samples_conserved": "cohort",
    "qc.hwe_distribution": "hwe", "qc.sample_distribution": "outliers",
    "kinship.related_pairs": "relatedness", "sig.union": "union", "genes.annotated": "annotation",
    "source.vcf": "provenance", "conversion.gate": "provenance", "qc.diagnostics": "provenance",
    "report_persisted": "provenance", "heritability.gate": "heritability",
    "heritability.result": "heritability", "verifier_internal": "incomplete",
}
_SUFFIXES = {
    "genotypes": "genotypes", "quality": "quality", "dp_zero": "zero-depth", "dp_zero_mask": "zero-depth",
    "genotype_completeness": "quality", "samples": "cohort", "range": "outliers",
    "index_coverage": "index", "index_probe": "index", "index": "index",
    "changed": "provenance", "p_valid": "fit", "p_constant": "fit", "beta": "fit",
    "pcol": "fit", "snp_set": "union",
}


def check_events(report):
    severity = {"pass": 0, "review": 1, "fail": 2}
    events = {}
    for check in report.checks:
        if check.skipped:
            continue
        code = _CHECKS.get(check.name) or _SUFFIXES.get(check.name.rsplit(".", 1)[-1])
        if not check.passed and check.name in report.incomplete_checks:
            if "超时" in check.detail or "rc=124" in check.detail or "timeout" in check.detail.lower():
                code = "scan-timeout"
            elif not code:
                code = "incomplete"
        if not code or (check.passed and report.blocked):
            continue
        if check.name == "conversion.gate" and check.level == "warn":
            continue
        status = "pass" if check.passed else "fail" if check.level == "hard" else "review"
        if severity[status] > severity.get(events.get(code), -1):
            events[code] = status
    return events
