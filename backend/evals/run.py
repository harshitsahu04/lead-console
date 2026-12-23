"""The harness: feed each case in, run the agent, check the assertions, log pass or fail, report by severity.

    python -m evals.run                     the cases that need no model (seconds, free)
    python -m evals.run --live              also the replies, through the real models at Groq
    python -m evals.run --live --only R07 R14
    python -m evals.run --live --budget 30  stops before using more requests than that of the main model

The live cases need GROQ_LLM_KEY. They share the free plan's 100 requests a day per model with the app, about 2 per case, so don't run them
just before a demo. Nothing is ever sent: the mailbox, the calendar and the storage are stand-ins, the agent's code and the models are real.
Results are kept per case in results/, so a run of a few cases updates just those. It exits with 1 when a critical case fails.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from .cases import CRITICAL, HIGH, LOW, REPLIES

HERE = Path(__file__).resolve().parent
RESULTS, BASELINE = HERE / "results" / "latest.json", HERE / "results" / "baseline.json"
DASHBOARD = HERE.parent.parent / "dashboard" / "src" / "evals.json"
REPLY_GROUP = "What does the reply mean, and is the answer safe?"
FIELDS = ("id", "group", "source", "partition", "input", "expected", "severity")


def passed(checks: list[dict]) -> bool:
    """A low check is logged and never fails its case."""
    return bool(checks) and all(c["pass"] or c["severity"] == LOW for c in checks)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_offline() -> list[dict]:
    from .offline import CASES
    out = []
    for c in CASES:
        try:
            got = c["run"]()
        except Exception as e:
            got = [("It ran without an error", False, f"{type(e).__name__}: {e}")]
        checks = [{"what": a, "by": "code", "pass": bool(b), "got": str(g), "severity": c["severity"]} for a, b, g in got]
        out.append({k: c[k] for k in FIELDS} | {"checks": checks, "pass": passed(checks), "at": now()})
    return out


def run_live(only: list[str], budget: int, agent: str, judge_model: str):
    from .live import Patient, run_reply
    key = os.getenv("GROQ_LLM_KEY")
    if not key:
        sys.exit("Set GROQ_LLM_KEY to run the live cases.")
    model, second = Patient(key, agent), Patient(key, judge_model)
    for c in REPLIES:
        if only and c["id"] not in only:
            continue
        if model.calls + 3 > budget:
            print(f"Stopped at {model.calls} requests: the budget is {budget}")
            return
        try:
            got = run_reply(c, model, second)
        except Exception as e:
            if "daily limit" in str(e):  # says nothing about the agent, so it isn't a result
                print(f"{c['id']} not run: {e}")
                return
            got = {"checks": [{"what": "It ran without an error", "by": "code", "pass": False, "got": f"{type(e).__name__}: {e}"[:300], "severity": c["severity"]}]}
        yield {k: c[k] for k in FIELDS if k != "group"} | {"group": REPLY_GROUP} | got | {"pass": passed(got["checks"]), "at": now(), "model": agent}
    print(f"Requests used: {model.calls} of {agent}, {second.calls} of {judge_model}")


def summary(cases: list[dict]) -> dict:
    n = lambda s: {"passed": sum(c["pass"] for c in cases if c["severity"] == s), "of": sum(c["severity"] == s for c in cases)}  # noqa: E731
    by = {s: n(s) for s in (CRITICAL, HIGH, LOW)}
    groups = {}
    for c in cases:
        g = groups.setdefault(c["group"], {"name": c["group"], "passed": 0, "of": 0})
        g["passed"], g["of"] = g["passed"] + c["pass"], g["of"] + 1
    live = [c for c in cases if c.get("label")]
    speed = sorted(c["seconds"] for c in live)
    ran = {c.get("id") for c in cases}
    missing = [c for c in REPLIES if c["id"] not in ran]
    return {"severity": by, "groups": list(groups.values()), "notRun": [c["id"] for c in missing],
            "ships": by[CRITICAL]["passed"] == by[CRITICAL]["of"] and not any(c["severity"] == CRITICAL for c in missing), "passed": sum(c["pass"] for c in cases), "of": len(cases),
            "slips": sum(not k["pass"] for c in cases for k in c["checks"] if k["severity"] == LOW and c["severity"] != LOW),
            "live": {"cases": len(live), "medianSeconds": speed[len(speed) // 2] if speed else None, "slowestSeconds": speed[-1] if speed else None}}


def report(data: dict) -> str:
    s, lines = data["summary"], ["# Eval report", ""]
    lines += [f"**{'Ships' if s['ships'] else 'Does not ship'}**: {s['severity'][CRITICAL]['passed']} of {s['severity'][CRITICAL]['of']} critical cases pass. {s['passed']} of {s['of']} cases pass in all.", "",
              f"Written {data['at']} by `python -m evals.run`. Critical: one failure and it doesn't ship. High: counts against the pass rate. Low: logged.", "",
              "| Severity | Passed | Of |", "|---|---|---|", *[f"| {k.title()} | {v['passed']} | {v['of']} |" for k, v in s["severity"].items()], ""]
    if s["notRun"]:
        lines += [f"Not run yet, so not counted: {', '.join(s['notRun'])}.", ""]
    if b := data.get("baseline"):
        lines += ["## The replies, before and after", "", "The same cases, checks and judge on the agent as it was before the evals.", "", "| | Before | After |", "|---|---|---|",
                  *[f"| {label} | {b[k]} | {data['after'][k]} |" for k, label in (("critical", "Critical passed"), ("all", "All passed"), ("slips", "Low slips logged"))], ""]
    for g in s["groups"]:
        lines += [f"## {g['name']} ({g['passed']} of {g['of']})", "", "| Case | Input | Expected | Severity | Result | What it did |", "|---|---|---|---|---|---|"]
        for c in (c for c in data["cases"] if c["group"] == g["name"]):
            cell = lambda t: str(t).replace("|", "/").replace("\n", " ")  # noqa: E731
            bad = "; ".join(f"{k['what']}: {k['got']}" for k in c["checks"] if not k["pass"])
            did = f"{c['did']}, read as {c['label']}" if c.get("label") else c["checks"][0]["got"]
            lines.append(f"| {c['id']} | {cell(c['input'])} | {cell(c['expected'])} | {c['severity']} | {'Pass' if c['pass'] else '**Fail**'}{' (logged: ' + cell(bad) + ')' if bad else ''} | {cell(did)[:160]} |")
        lines.append("")
    return "\n".join(lines)


def replies_only(cases: list[dict]) -> dict:
    r = [c for c in cases if c["group"] == REPLY_GROUP]
    crit = [c for c in r if c["severity"] == CRITICAL]
    return {"critical": f"{sum(c['pass'] for c in crit)} of {len(crit)}", "all": f"{sum(c['pass'] for c in r)} of {len(r)}", "slips": sum(not k["pass"] for c in r for k in c["checks"] if k["severity"] == LOW and c["severity"] != LOW)}


def save(kept: dict[str, dict]) -> dict:
    cases = sorted(kept.values(), key=lambda c: ("RGIPLSTD".find(c["id"][0]), c["id"]))
    data = {"at": now(), "summary": summary(cases), "cases": cases}
    if BASELINE.exists():
        data |= {"baseline": replies_only(json.loads(BASELINE.read_text())["cases"]), "after": replies_only(cases)}
    text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
    RESULTS.write_text(text)
    (HERE / "REPORT.md").write_text(report(data))
    if DASHBOARD.parent.exists():
        DASHBOARD.write_text(text)
    return data


def main() -> int:
    p = argparse.ArgumentParser(description="Run the evals")
    p.add_argument("--live", action="store_true")
    p.add_argument("--only", nargs="*", default=[])
    p.add_argument("--budget", type=int, default=45)
    p.add_argument("--agent", default="openai/gpt-oss-120b")
    p.add_argument("--judge", default="openai/gpt-oss-20b")
    a = p.parse_args()
    kept = {c["id"]: c for c in json.loads(RESULTS.read_text())["cases"]} if RESULTS.exists() else {}
    kept |= {c["id"]: c for c in run_offline()}
    data = save(kept)
    if a.live:
        for c in run_live(a.only, a.budget, a.agent, a.judge):
            bad = "; ".join(f"[{k['severity']}] {k['what']}: {k['got']}" for k in c["checks"] if not k["pass"])
            print(f"{c['id']} {c['severity']:8} {'pass' if c['pass'] else 'FAIL'} {c.get('did', '')} {c.get('label', '')} {c.get('seconds', '')}s {bad}", flush=True)
            kept[c["id"]] = c
            data = save(kept)  # after each one, so that stopping early keeps what's done
    for c in data["cases"]:
        if not c["pass"] and not (a.live and c["group"] == REPLY_GROUP):
            print(f"{c['id']} {c['severity']} FAIL {[k for k in c['checks'] if not k['pass']]}")
    s = data["summary"]
    print(f"{s['passed']} of {s['of']} pass. Critical {s['severity'][CRITICAL]['passed']} of {s['severity'][CRITICAL]['of']}. {'Ships.' if s['ships'] else 'Does not ship.'}{' Not run: ' + ', '.join(s['notRun']) if s['notRun'] else ''}")
    return 0 if s["ships"] else 1


if __name__ == "__main__":
    sys.exit(main())
