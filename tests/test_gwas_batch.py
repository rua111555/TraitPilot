"""Regression tests for the ordinary Agent entry point and public-data contracts."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import threading
import subprocess
import time

import httpx
import pandas as pd
import pytest

from skill_agent.agent import Agent
from skill_agent.config import Config
from skill_agent.gwas import GWASRequest, run_cancellable
from skill_agent.skills import SkillRegistry
from skill_agent.tools import ToolSet, ToolResult
from skill_agent.permissions import PermissionModel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/gwas-pipeline/scripts"))
from batch_design import Plan, samples, read_table
from batch_association import select, paired
from batch_evidence import map_rsid
from fetch_public import fetch
from gwas_batch import state, tree


def context(root):
    cfg = Config(
        "https://unused.invalid", "dummy", "test", cwd=root, project=root, stream=False, error_learning=False
    )
    registry = SkillRegistry(ROOT)
    model = PermissionModel(restrict_paths=True, roots=[root])
    tools = ToolSet(registry, root, permission_model=model)
    return Agent(cfg, registry, tools), tools


def test_run_only_for_explicit_request_and_no_shell(tmp_path):
    agent, tools = context(tmp_path)
    manifest = tmp_path / "study.json"
    manifest.write_text("{}")
    assert "GWAS" not in [s["name"] for s in tools.schemas_for(None)]
    steps = iter([("Bash", {"command": "touch injected"}), ("Skill", {"skill": "gwas-pipeline"})])

    def scripted(**params):
        assert {t["name"] for t in params["tools"]} == {"Skill", "GWAS"}
        item = next(steps, None)
        if not item:
            return [{"type": "text", "text": "已完成"}], "end_turn", 10
        return [{"type": "tool_use", "name": item[0], "id": item[0], "input": item[1]}], "tool_use", 8

    agent.client.create = scripted
    assert "尚未" in agent.answer("/gwas-run study.json")
    assert not agent.batch_complete and not (tmp_path / "injected").exists()
    assert tools.gwas_request is None and tools.execute("GWAS", {"action": "report"}).is_error
    assert "未启动" in agent.answer("/gwas-run ../outside.json")


def test_status_is_fresh_and_cannot_authorize_another_plan(tmp_path, monkeypatch):
    _, tools = context(tmp_path)
    tools.spill_dir = tmp_path
    tools.spill_threshold = 5
    f = tmp_path / "plan.json"
    f.write_text("{}")
    tools.gwas_request = GWASRequest(tools, "plan.json", None)
    seen = []

    def fixed(a):
        seen.append(a["command"])
        return ToolResult(
            "$ fixed\n"
            + json.dumps(
                {
                    "complete": len(seen) > 1,
                    "directory": str(tmp_path),
                    "result": {"abbreviated": True, "entries": 80},
                }
            )
        )

    monkeypatch.setattr(tools._tools["Bash"], "executor", fixed)
    tools.idempotency.enabled = True
    for done in [False, True]:
        assert not tools.execute("GWAS", {"action": "status"}).is_error
        assert tools.gwas_request.completed == done
    assert len(seen) == 2 and all(sha256(f.read_bytes()).hexdigest() in s for s in seen)
    assert tools.execute("GWAS", {"action": "execute arbitrary SQL"}).is_error


def test_large_results_preserve_next_and_completion():
    from gwas_batch import encode_reply

    for done in (False, True):
        step = None if done else "report"
        payload = dict(complete=done, next=step, directory="/test", result={"x": "A" * 80000})
        reply = json.loads(encode_reply(payload))
        assert reply["complete"] == done and reply["next"] == step
        assert reply["result"]["abbreviated"]


def test_verified_receipt_stops_model_and_explains_empty_results(tmp_path, monkeypatch):
    agent, tools = context(tmp_path)
    (tmp_path / "request.json").write_text("{}")
    h = dict(n=130, h2=0.6, ci_low=0.53, ci_high=0.66, decision="skip")
    scan = dict(lead="rs1", chrom=3, bp=51, p=0.0001, hits=0, tested=1520)
    report = dict(
        A=dict(heritability=h),
        B=dict(
            heritability=dict(h, decision="uncertain", ci_high=0.72),
            primary=dict(scan=scan, lambda_gc=0.87, comparison=None),
        ),
    )
    payload = dict(complete=True, directory=str(tmp_path), result=report)
    monkeypatch.setattr(
        tools._tools["Bash"], "executor", lambda args: ToolResult("$ fixed\n" + json.dumps(payload))
    )
    turns = iter(
        [([{"type": "tool_use", "name": "GWAS", "id": "id1", "input": {"action": "status"}}], "tool_use", 5)]
    )
    agent.client.create = lambda **kwargs: next(turns)
    streamed = []
    reply = agent.answer("/gwas-run request.json", on_delta=streamed.append)
    assert agent.batch_complete and reply == "".join(streamed)
    assert "跳过关联" in reply and "无过线标记" in reply and "仅报告独立分析" in reply
    assert "rs1" in reply and "report/report.md" in reply and tools.gwas_request is None


def test_cancel_foreground_group(tmp_path):
    cancel = threading.Event()
    timer = threading.Timer(0.1, cancel.set)
    timer.start()
    target = tmp_path / "late"
    code = "import time,pathlib; time.sleep(1); pathlib.Path('late').touch()"
    with pytest.raises(subprocess.TimeoutExpired):
        run_cancellable([sys.executable, "-c", code], dict(cwd=tmp_path, timeout=4), cancel)
    timer.join()
    time.sleep(0.6)
    assert not target.exists()


def plan_in(tmp_path, monkeypatch, **changes):
    import batch_design

    monkeypatch.setattr(batch_design.shutil, "which", lambda cmd: cmd)
    spec = dict(
        bfile="raw", autosomes=4, species="test_species", assembly="v1", traits={"yield": {"fam_column": 6}}
    )
    spec.update(changes)
    p = tmp_path / "test.json"
    p.write_text(json.dumps(spec))
    return Plan(p, sha256(p.read_bytes()).hexdigest(), [tmp_path])


def test_inputs_paths_and_assembly(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="越过"):
        plan_in(tmp_path, monkeypatch, bfile="../outside")
    with pytest.raises(ValueError, match="组装"):
        plan_in(tmp_path, monkeypatch, annotation=dict(assembly="v2"))
    with pytest.raises(ValueError):
        plan_in(tmp_path, monkeypatch, traits={"../bad": {"fam_column": 7}})
    with pytest.raises(ValueError):
        plan_in(tmp_path, monkeypatch, misnamed_threshold=0.5)
    with pytest.raises(ValueError):
        plan_in(tmp_path, monkeypatch, grm="external", qc={"maf": 0.01})


def test_bind_inputs_and_reject_tampering(tmp_path, monkeypatch):
    plan = plan_in(tmp_path, monkeypatch)
    for p in plan.files:
        p.write_text("test")
    plan.root.mkdir()
    assert state(plan) == "prepare"
    d = plan.root / "prepare"
    d.mkdir()
    (d / "stat").write_text("a")
    (plan.root / ".stages").mkdir()
    (plan.root / ".stages/prepare.json").write_text(json.dumps(tree(d)))
    assert state(plan) == "heritability"
    (d / "stat").write_text("b")
    with pytest.raises(ValueError, match="变动"):
        state(plan)
    plan.files[0].write_text("another")
    with pytest.raises(ValueError, match="输入或清单"):
        state(plan)


def test_two_weight_columns_and_missingness(tmp_path, monkeypatch):
    p = plan_in(
        tmp_path,
        monkeypatch,
        traits={"milk": {"pheno": "data", "qcovar": "weights", "covar": "categories"}},
        sensitivity="omit_quantitative",
        allow_missing=True,
    )
    ids = pd.MultiIndex.from_tuples([("F", str(i)) for i in range(13)], names=["FID", "IID"])
    (tmp_path / "data").write_text("FID IID milk\n" + "".join(f"F {i} {i}.5\n" for i in reversed(range(12))))
    (tmp_path / "weights").write_text("FID IID w1 w2\n" + "".join(f"F {i} {i} {i*i}\n" for i in range(13)))
    (tmp_path / "categories").write_text("FID IID herd\n" + "".join(f"F {i} {i%2}\n" for i in range(13)))
    out = tmp_path / "test"
    x = p.align("milk", None, ids, None, out)
    assert x["n"] == 12 and x["excluded"] == 1
    assert list(samples(read_table(out / "pheno.tsv")).milk)[:2] == ["0.5", "1.5"]
    assert read_table(out / "primary.tsv").shape == (12, 5)
    assert read_table(out / "sensitivity.tsv").shape == (12, 3)
    assert not (out / "sensitivity.qcov").exists()
    with (tmp_path / "data").open("a") as f:
        f.write("F 0 999\n")
    with pytest.raises(ValueError, match="重复"):
        p.align("milk", None, ids, None, out)


def test_fdr_and_partial_comparison(tmp_path):
    df = pd.DataFrame(dict(Chr=[1] * 4, bp=[8, 5, 10, 23], p=[0.2, 0.01, 0.5, 0.001]))
    q, b = select(df, {"bh": 0.05})
    assert b.tolist() == [False, True, False, True]
    assert q == pytest.approx([0.2 * 4 / 3, 0.02, 0.5, 0.004])
    summary = paired(df.iloc[:3][::-1], df, {"p": 0.05}, tmp_path)
    assert summary["missing_hits"] == 1 and summary["shared_hits"] == 1 and not summary["same_peak"]
    assert summary["top_matched"] == 3 and summary["max_delta_logp"] == 0
    with pytest.raises(ValueError):
        paired(df, pd.concat([df, df]), {"p": 0.05}, tmp_path)


def test_rsid_remap_needs_one_matching_locus():
    from types import SimpleNamespace

    site = dict(
        seq_region_name="2",
        start=101,
        end=101,
        coord_system="chromosome",
        assembly_name="current",
        allele_string="A/T",
        strand=1,
    )
    result = {"name": "rs1", "mappings": [site]}
    source = SimpleNamespace(query=lambda *args: result, assembly="current", species="any")
    row = SimpleNamespace(SNP="rs1", Chr=2, A1="A", A2="T")
    assert map_rsid(source, row)[0]["pos"] == 101
    result["mappings"].append(site)
    assert map_rsid(source, row)[0] is None
    result["mappings"].pop()
    site["allele_string"] = "C/T"
    assert map_rsid(source, row)[0] is None


def test_resume_download_and_fail_closed(tmp_path):
    data = b"0123456789"
    dest = tmp_path / "public"
    tmp_path.joinpath("public.partial").write_bytes(data[:3])
    requests = []

    def server(request):
        start, end = map(int, request.headers["range"][6:].split("-"))
        requests.append((start, end))
        return httpx.Response(
            206, headers={"content-range": f"bytes {start}-{end}/10"}, content=data[start : end + 1]
        )

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        fetch("https://example.org/public", dest, len(data), sha256(data).hexdigest(), 4, client)
        assert requests == [(3, 6), (7, 9)] and dest.read_bytes() == data
        with pytest.raises(ValueError, match="校验不符"):
            fetch("https://example.org/public", tmp_path / "bad", 10, "0" * 64, 5, client)
        assert not (tmp_path / "bad").exists()
