"""Only the current model-selected stage can run, using an immutable approved plan."""

from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import json
import sys
import traceback

from batch_design import Plan, read_object, save, require, sha256


def tree(folder):
    result = {}
    for path in sorted(folder.rglob("*")):
        require(not path.is_symlink(), "产物路径不得为符号链接")
        if path.is_file():
            result[str(path.relative_to(folder))] = sha256(path)
    return result


def state(plan):
    stamps = plan.root / ".stages"
    inputs = plan.fingerprint()
    identity = dict(inputs=inputs, manifest=plan.digest)
    if not (plan.root / "identity.json").exists():
        require(not list(plan.root.glob("[!.]*")), "请为新清单使用空的运行目录")
        save(plan.root / "identity.json", identity)
    require(
        read_object(plan.root / "identity.json") == identity,
        "输入或清单变化，不能复用旧结果。请用新的清单文件名。",
    )
    for step in plan.steps:
        marker = stamps / (step + ".json")
        if not marker.exists():
            return step
        require(read_object(marker) == tree(plan.root / step), f"{step} 产物变动，禁止继续或宣称成功")
        if step == "compare":
            refs = read_object(plan.root / "compare/summary.json")
            for t, meta in refs.items():
                require(
                    sha256(plan.resolve(plan.traits[t]["reference"]["path"])) == meta["reference_sha256"],
                    "已比对的参考统计发生变化",
                )
    return None


def invoke(plan, action):
    from batch_association import estimates, scan, compare
    from batch_evidence import annotate, report

    step = state(plan)
    if action != "status" and step:
        if action != step:
            require(
                action in plan.steps and plan.steps.index(action) < plan.steps.index(step),
                f"不能跳步，下一步应为 {step}",
            )
        else:
            d = plan.root / action
            d.mkdir(exist_ok=True)
            if action == "prepare":
                result = plan.prepare(d)
            else:
                result = {
                    "heritability": estimates,
                    "associate": scan,
                    "annotate": annotate,
                    "compare": compare,
                    "report": report,
                }[action](plan, d)
            save(d / "summary.json", result)
            require(state(plan) == action, "运行期间上游状态变化")
            save(plan.root / ".stages" / (action + ".json"), tree(d))
        step = state(plan)
    if step is None:
        brief = read_object(plan.root / "report/summary.json")
    elif action == "status":
        brief = {
            "species": plan.cfg["species"],
            "assembly": plan.cfg["assembly"],
            "traits": list(plan.traits),
            "models": {t: plan.models(t) for t in plan.traits},
            "steps": plan.steps,
            "online": plan.ann.get("online", False),
            "public_gene_sets": plan.review.get("online", False),
            "public_gene_lookup": plan.review.get("gene_online", False),
        }
    else:
        brief = read_object(plan.root / action / "summary.json")
    return dict(complete=step is None, next=step, directory=str(plan.root), result=brief)


def encode_reply(payload):
    """Keep the next action parseable even with hundreds of traits or long annotations."""
    text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    if len(text) <= 24000:
        return text
    result = payload["result"]
    summary = dict(
        entries=len(result),
        abbreviated=True,
        note="完整结果见相应阶段的 summary.json，不要外推未显示的记录。",
    )
    if payload["complete"]:
        summary["report"] = "report/report.md"
    return json.dumps({**payload, "result": summary}, ensure_ascii=False)


def main(path, digest, action, *roots):
    plan = Plan(path, digest, roots)
    plan.root.mkdir(exist_ok=True)
    require(not any(p.is_symlink() for p in plan.root.rglob("*")), "运行目录包含符号链接")
    with (plan.root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        event = {"utc": datetime.now(timezone.utc).isoformat(), "action": action, "manifest": digest}
        try:
            payload = invoke(plan, action)
            event.update(ok=True, next=payload["next"])
            print(encode_reply(payload))
        except Exception as exc:
            event.update(ok=False, error=type(exc).__name__)
            with (plan.root / ".diagnostic.log").open("a") as log:
                traceback.print_exc(file=log)
            raise
        finally:
            with (plan.root / ".events.jsonl").open("a") as log:
                print(json.dumps(event), file=log)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as exc:
        sys.exit(f"GWAS {type(exc).__name__}: {exc}")
