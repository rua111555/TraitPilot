#!/usr/bin/env bash
# WGS writes a new indexed VCF. GWAS emits a VCF stream for PLINK.
set -euo pipefail
mode="$1"
input="$2"
shift 2
header=$(bcftools view -h "$input")
if ! grep -q '^##FORMAT=<ID=GT,' <<< "$header"; then
    echo "缺少 FORMAT/GT，不能校验分型" >&2
    exit 1
fi
mask_depth() {
    bcftools +setGT -Ou -- -t q -n . -i 'FMT/DP=0'
}
if ! grep -q '^##FORMAT=<ID=DP,' <<< "$header"; then
    if [[ "$mode" != gwas || "${TRAITPILOT_GT_ONLY:-0}" != 1 ]] ||
       grep -Eq '^##(FORMAT=<ID=GQ,|GATKCommandLine)' <<< "$header"; then
        echo "缺少 FORMAT/DP，不能排查零深度。请使用带分型质量的原始 VCF。" >&2
        exit 1
    fi
    mask_depth() { cat; }
fi
case "$mode" in
    gwas)
        # Optional -r region for sharding. PLINK recomputes frequencies from GT.
        bcftools view -Ou -f PASS -m2 -M2 -v snps "$@" "$input" |
            mask_depth | bcftools view -Ov
        ;;
    wgs)
        output="$1"
        if [[ "$input" == "$output" || "$input" -ef "$output" ]]; then
            echo "必须保留位点过滤后的输入 VCF" >&2
            exit 1
        fi
        if [[ -e "$output.csi" ]]; then
            echo "发现旧 CSI，请使用新前缀，避免误读索引" >&2
            exit 1
        fi
        # Keep a diagnostic file with the original calls. Recompute counts
        # derived from GT after masking. Do not change read-level INFO/DP.
        tmp=$(mktemp "$output.tmp.XXXXXXXX")
        trap 'rm -f -- "$tmp" "$tmp.tbi"' EXIT
        bcftools view -Ou "$input" | mask_depth |
            bcftools +fill-tags -Oz -o "$tmp" -- -t AC,AN,AF,NS
        bcftools index -t "$tmp"
        mv -- "$tmp" "$output"
        mv -- "$tmp.tbi" "$output.tbi"
        ;;
    *) echo "usage: mask_zero_depth.sh wgs INPUT OUTPUT | gwas INPUT [-r REGION]" >&2; exit 2 ;;
esac
