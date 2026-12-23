"""Fetch only the tag panel, trait files, published P values and annotation resources."""
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from study import DATA, WORK, RAW, TRAITS, GRM, inputs, checksums, verify_file

GIGADB="https://s3.ap-northeast-1.wasabisys.com/gigadb-datasets/live/pub/10.5524/100001_101000/100894/"
ENSEMBL="https://ftp.ensembl.org/pub/release-113/gff3/sus_scrofa/"
PMC="https://pmc-oa-opendata.s3.amazonaws.com/PMC8290195.1/giab048_supplemental_figures_and_tables.zip"
RESEARCH=WORK/"research"


def retrieve(url, dest, valid, size=None):
    dest.parent.mkdir(exist_ok=True,parents=True)
    if dest.is_file() and valid(dest):
        return
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        tmp=Path(tmp)
        def part(start):
            out=tmp/str(start)
            args=[]
            if size:
                length=min(5242880,size-start)
                args=["--range",f"{start}-{start+length-1}"]
            for i in range(6):
                proc=subprocess.run(["curl","-fsSL","--max-time","180","--connect-timeout","20",
                                     *args,url,"-o",out])
                if proc.returncode==0 and (not size or out.stat().st_size==length):
                    return out
                time.sleep(2+i)
            raise ValueError(f"下载中断 {url} @ {start}")
        if size:
            with ThreadPoolExecutor(4) as pool, (tmp/"combined").open("wb") as stream:
                for path in pool.map(part,range(0,size,5242880)):
                    with path.open("rb") as chunk:
                        shutil.copyfileobj(chunk,stream)
            result=tmp/"combined"
        else:
            result=part(0)
        if not valid(result):
            raise ValueError("下载文件校验失败 "+str(dest))
        result.replace(dest)


def md5(expected):
    def check(path):
        h=hashlib.md5()
        with path.open("rb") as f:
            for block in iter(lambda:f.read(1<<20),b""):
                h.update(block)
        return h.hexdigest()==expected
    return check


def main():
    retrieve(GIGADB+"100894.md5",DATA/"100894.md5",md5("b427eef8b8fe45e31ae4b43f2ccab7b4"))
    manifest=checksums()
    paths=[Path(str(RAW)+"."+e) for e in ("bed","bim","fam")]
    paths += [Path(str(GRM)+".grm."+e) for e in ("bin","N.bin","id")]
    paths += [p for t in TRAITS for p in inputs(t)+[WORK/"ref"/(t+".pvalue")]]
    def fetch(p):
        retrieve(GIGADB+"data_file_for_scripts_command_lines/"+p.name,p,md5(manifest[p.name]),
                 181063403 if p.suffix==".bed" else None)
        verify_file(p,manifest)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch,paths))
    retrieve(PMC,RESEARCH/"paper.zip",md5("bcac234a0daf14b9a407594280ade04b"),62292139)
    sums=RESEARCH/"ensembl.checksums"
    retrieve(ENSEMBL+"CHECKSUMS",sums,lambda p:"Sscrofa11.1.113.primary_assembly.18." in p.read_text())
    checks={s.split()[-1]:int(s.split()[0]) for s in sums.read_text().splitlines() if s.strip()}
    def get_gff(c):
        name=f"Sus_scrofa.Sscrofa11.1.113.primary_assembly.{c}.gff3.gz"
        dest=RESEARCH/name
        retrieve(ENSEMBL+name,dest,lambda p:int(subprocess.check_output(["sum",p]).split()[0])==checks[name])
        return dest
    with ThreadPoolExecutor(4) as pool:
        files=list(pool.map(get_gff,range(1,19)))
    # Build a small gene track for S6. Full chromosome files are retained for feature typing.
    target=DATA/"pig.gff3.gz"
    with gzip.open(target.with_suffix(".pending"),"wt") as out:
        out.write("##gff-version 3\n#!genome-build Sscrofa11.1\n")
        for p in files:
            with gzip.open(p,"rt") as stream:
                for s in stream:
                    if not s.startswith("#") and s.split("\t",3)[2] in {"gene","pseudogene"}:
                        out.write(s)
    if not target.exists() or gzip.decompress(target.read_bytes())!=gzip.decompress(target.with_suffix(".pending").read_bytes()):
        target.with_suffix(".pending").replace(target)
    else:
        target.with_suffix(".pending").unlink()
    print(f"已核验 {len(paths)} 个 GigaDB 文件、论文补充表和 18 条常染色体注释。")


if __name__=="__main__":
    main()
