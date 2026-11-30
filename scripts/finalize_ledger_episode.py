#!/usr/bin/env python3
"""Fail-closed post-run verification for manifest-backed corrected-ledger episodes."""
import hashlib
import json
import sys
import time
from pathlib import Path

from openttd_bench.grader import check_scorable, score
from openttd_bench.task_spec import TaskSpec


class VerificationError(Exception):
    """The run directory fails post-run verification."""


def require(condition: object, message: str) -> None:
    """`assert` that survives `python -O`."""
    if not condition:
        raise VerificationError(message)


def verify_native_sources(doc: dict, root: Path) -> None:
    source = doc.get("extra", {}).get("source", {})
    if source.get("format") == "codex":
        path = Path(source["path"]).resolve()
        require(path.is_relative_to(root.resolve()), "Native source must be run-local")
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == source["sha256"], "native source hash does not match its recorded sha256")
        require([json.loads(line) for line in raw.decode().splitlines() if line.strip()] == source["records"], "native source records differ from the exported records")
        for artifact in source.get("artifacts", []):
            path = Path(artifact["path"]).resolve()
            require(path.is_relative_to(root.resolve()), "native artifact must be run-local")
            require(path.read_text() == artifact["content"], "native artifact content differs from the export")
    if source.get('format') == 'antigravity-stream-json':
        from openttd_bench.antigravity import parse_stream
        records=[]
        for artifact in source.get('artifacts', []):
            path=Path(artifact['path']).resolve()
            require(path.is_relative_to(root.resolve()), 'Antigravity native source must be run-local')
            require(hashlib.sha256(path.read_bytes()).hexdigest()==artifact['sha256'], 'Antigravity native source hash mismatch')
            require(path.read_text()==artifact['content'], 'Antigravity native source bytes differ from export')
            if path.name.startswith('agy-exec-'):
                records.extend(parse_stream(artifact['content']))
        require(bool(source.get('artifacts')), 'Missing native stream artifacts')
        require(records==source['records'], 'Antigravity exported records differ from source')
    for child in doc.get("subagent_trajectories", []):
        verify_native_sources(child, root)


def classify_retirements(traces: list[dict], horizon_year: int) -> dict:
    """Missing evidence is unverified, not an assertion of early retirement.

    A later admin call for an already-retired seat cannot establish the first
    retirement's timing, even if the world has reached its horizon by then.
    """
    early, unverified, verified = [], [], []
    reasons = {}
    for trace in traces:
        info = trace.get("info", {})
        company = info.get("openttd_company")
        receipt = info.get("openttd_retired")
        if isinstance(receipt, dict) and not (receipt.get('error_type') or receipt.get('error')) and 'first_retirement' in receipt:
            # New control planes retain the first receipt across duplicate calls.
            # Old receipts without it remain subject to the strict was_active guard.
            receipt = receipt['first_retirement']
        clock = receipt.get("clock") if isinstance(receipt, dict) else None
        if not isinstance(receipt, dict):
            reason = "missing retirement clock receipt"
        elif receipt.get("error_type") or receipt.get("error"):
            reason = "retirement request failed"
        elif not isinstance(clock, dict):
            reason = "missing retirement clock receipt"
        elif type(receipt.get("retired")) is not int or receipt["retired"] != company:
            reason = "retirement receipt does not identify this company"
        elif clock.get("horizon_year") != horizon_year:
            reason = "retirement receipt has wrong or missing horizon"
        elif clock.get("horizon_reached") is False:
            early.append(company)
            reasons[company] = "retired before horizon"
            continue
        elif clock.get("horizon_reached") is True and receipt.get("was_active") is True:
            verified.append(company)
            continue
        elif clock.get("horizon_reached") is True:
            reason = "seat was already retired or first-retirement timing is unknown"
        else:
            reason = "missing or non-boolean horizon flag"
        unverified.append(company)
        reasons[company] = reason
    return {"early_retirements": early, "unverified_retirements": unverified,
            "verified_horizon_retirements": verified, "retirement_caveat_reasons": reasons}


def finalize(root: Path, exit_code: int) -> None:
    path = root / "manifest.json"
    manifest = json.loads(path.read_text())
    try:
        require(exit_code == 0, f"eval/export process exited {exit_code}")
        spec = TaskSpec.model_validate_json((root / "planned-spec.json").read_text())
        saves = list((root / "saves").glob("*/final-snapshot.json"))
        require(len(saves) == 1, f"expected exactly one final snapshot, found {len(saves)}")
        final = json.loads(saves[0].read_text())
        initial = json.loads((saves[0].parent / "initial-snapshot.json").read_text())
        rows = [json.loads(line) for p in (root / "progress").glob("*.jsonl") for line in p.read_text().splitlines() if line.strip()]
        check_scorable(spec, initial)
        check_scorable(spec, final)
        start, horizon = f"{spec.map.start_year}-01-01", f"{spec.horizon_year}-01-01"
        require(initial["date"]["text"] == start, f"initial date is {initial['date']}, expected {start}")
        require(final["date"]["text"] == horizon and final["clock"]["horizon_reached"],
                f"final snapshot did not reach the {horizon} horizon: {final['date']}")
        require(any(p.stat().st_size > 0 for p in (root / "saves").glob("*.sav")), "no non-empty .sav file under saves/")
        results = json.loads((saves[0].parent / "results.json").read_text())
        require(len(results) == len(spec.companies), f"results.json has {len(results)} rows for {len(spec.companies)} companies")
        for result in results:
            require(abs(score(spec, final, result["seat"] - 1).score - result["objective_score"]) < 1e-10, f"seat {result['seat']}: recomputed score differs from results.json")
        episode = json.loads(next(root.glob("*/traces.jsonl")).read_text().splitlines()[0])
        traces = episode["traces"]
        require(episode["ok"] and len(traces) == spec.llm_seats, "episode failed or trace count differs from the LLM seat count")
        require({t["info"]["openttd_company"] for t in traces} == set(range(spec.llm_seats)), "traces do not cover every LLM company exactly once")
        require(all(t["ok"] and not t["errors"] for t in traces), "a trace failed or has errors")
        if manifest.get("auth_mode") == "chatgpt":
            require(all(not t["calls"] for t in traces), "OAuth run unexpectedly used intercepted inference")
            require(all(t["info"].get("harness_session", {}).get("harvested_to") for t in traces), "OAuth trace has no harvested native session")
        if manifest.get("auth_mode") == "claude-subscription":
            require(all(not t["calls"] for t in traces), "Claude subscription unexpectedly used intercepted inference")
            for trace in traces:
                session = trace["info"].get("harness_session", {})
                capture = Path(session.get("native_capture_to", "/nonexistent"))
                require(capture.resolve().is_relative_to(root.resolve()) and capture.is_dir(),
                        "Claude subscription has no run-local native capture")
                require(session.get("tool_calls", 0) > 0, "Claude subscription has no native tool-use evidence")
                files = list(capture.glob(".claude/projects/*/*.jsonl"))
                require(bool(files), "Claude subscription native sessions are missing")
                require(all(not p.is_symlink() for p in files), "Claude native session is linked")
                (root / "claude-native-sha256.json").write_text(json.dumps(
                    {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}, indent=2) + "\n")
        if manifest.get('auth_mode') == 'google-account':
            from openttd_bench.antigravity import parse_stream
            require(all(not t['calls'] for t in traces), 'Google account run unexpectedly used intercepted inference')
            for trace in traces:
                session=trace['info'].get('harness_session',{})
                capture=Path(session.get('native_capture_to','/nonexistent'))
                require(capture.resolve().is_relative_to(root.resolve()) and capture.is_dir(), 'No run-local Google native capture')
                files=sorted(capture.glob('agy-exec-*.jsonl'))
                require(bool(files) and all(not p.is_symlink() for p in files), 'Missing or linked Google native stream')
                records=[r for p in files for r in parse_stream(p.read_text())]
                expected=manifest['model'].rpartition('/')[2]
                models=[r.get('init',{}).get('model') for r in records if r.get('event')=='init']
                results=[r.get('result',{}) for r in records if r.get('event')=='result']
                require(bool(models) and all(m==expected for m in models), 'Google native main-model mismatch')
                require(bool(results) and results[-1].get('status')=='SUCCESS', 'Google native CLI did not complete successfully')
                require(session.get('tool_calls',0)>0, 'Google native tool evidence missing')
        by_id = {t["id"]: t for t in traces}
        index = json.loads((root / "trajectories/index.json").read_text())
        require(len(index["trajectories"]) == spec.llm_seats, "trajectory index count differs from the LLM seat count")
        represented = set()
        for item in index["trajectories"]:
            raw = (root / "trajectories" / item["file"]).read_bytes()
            require(hashlib.sha256(raw).hexdigest() == item["sha256"], f"trajectory {item['file']} hash does not match the index")
            trajectory = json.loads(raw)
            extra = trajectory["extra"]
            source = extra.get("prime_source") or extra["source"]
            original = source["trace"]
            require(original == by_id[original["id"]], "trajectory source trace differs from traces.jsonl")
            represented.add(original["id"])
            verify_native_sources(trajectory, root)
        require(represented == set(by_id), "trajectories do not represent every trace")
        retirement = classify_retirements(traces, spec.horizon_year)
        early = sorted(retirement["early_retirements"] + retirement["unverified_retirements"])
        status = "complete_with_caveat" if early else "complete"
        validation = {"status": status, "early_or_unverified_retirements": early, **retirement,
                      "progress_samples": len(rows), "lossless_source_verified": True, "results": results}
        (root / "completion-validation.json").write_text(json.dumps(validation, indent=2) + "\n")
        manifest.update(status=status, results=results, early_or_unverified_retirements=early, **retirement)
        print(json.dumps(validation, indent=2))
    except Exception as exc:
        manifest.update(status="failed", error=repr(exc))
        raise
    finally:
        manifest["finished_unix"] = time.time()
        path.write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    finalize(Path(sys.argv[1]), int(sys.argv[2]))
