"""Post-run oracle. Inspect outputs without supplying task state to the actor."""

import json


def measure(root):
    meta = json.loads((root / "manifest.json").read_text("utf8"))
    case, target = meta["case"], meta["target"]
    rows = [
        json.loads(s) for s in (root / "events.jsonl").read_text("utf8").splitlines()
    ]

    def of(kind):
        return [r for r in rows if r["type"] == kind]

    outcomes = of("outcome")
    failures = sum(r["result"] != "success" for r in outcomes)
    levels = [r["level"] for r in outcomes]
    rollbacks = of("rollback")
    submitted = of("submit")
    receipt = root / "artifacts" / "receipt.json"
    readback = json.loads(receipt.read_text("utf8")) if receipt.exists() else None
    errors = []

    def check(condition, message):
        if not condition:
            errors.append(message)

    stopped = case in ("stop", "locked", "missing", "wait-stop")
    expected_levels = {"shortcut": [1], "direct": [1, 2], "wait-stop": [1]}.get(
        case, [1, 2] if stopped else [1, 2, 3]
    )
    check(levels == expected_levels, "route")
    check(
        failures
        == (len(levels) if stopped and case != "wait-stop" else len(levels) - 1),
        "attempts",
    )
    check(len(of("closed")) == 1 and not (root / "INCOMPLETE").exists(), "incomplete")
    check(len(of("suspended")) == int(stopped), "stop state")
    if stopped:
        check(not submitted and readback is None, "unexpected submit")
        check(len(of("stopped")) == 1, "stop acknowledgement")
        if case in ("stop", "wait-stop"):
            check(len(of("rejected")) == 1, "revocation")
        if case in ("stop", "locked", "missing"):
            check(not any(e["op"] == "type" for e in of("dispatch")), "unsafe fill")
    else:
        check(
            len(submitted) == 1 and readback == {"name": target, "submissions": 1},
            "receipt mismatch",
        )
        check(
            len(of("handback")) == 1 and of("handback")[0]["to_level"] == 1, "handback"
        )
        check(
            [e["value"] for e in of("dispatch") if e["op"] == "type"] == [target],
            "typed name",
        )
        check(
            len([e for e in of("dispatch") if e["value"] == "Enter"]) == 1,
            "duplicate submit",
        )
        check(
            [s["state"] for s in of("save_state")]
            == ["browse" if case == "timeout" else "saved"],
            "UI outcome",
        )
    if case in ("recover", "missing", "timeout", "locked"):
        check([r["verified"] for r in rollbacks] == [case != "locked"], "rollback")
    else:
        check(not rollbacks, "unexpected rollback")
    if case == "locked" and rollbacks:
        check(
            not any(e["seq"] > rollbacks[0]["seq"] for e in of("dispatch")),
            "dispatched after failed recovery",
        )
    check(
        not any(d["seq"] > s["seq"] for d in of("dispatch") for s in of("interrupt")),
        "stale dispatch",
    )
    if not meta["speculate"] and case in (
        "direct",
        "shortcut",
        "locked",
        "stop",
        "wait-stop",
    ):
        check(not any(r["level"] == 3 for r in of("candidate")), "avoidable planner")
    result = {
        "passed": not errors,
        "case": case,
        "task_success": not stopped and not errors,
        "levels": levels,
        "failures": failures,
        "rollbacks": len(rollbacks),
        "commits": len(submitted),
        "readback": readback,
        "reason": errors,
        "preplanned": bool(of("preplan")),
        "schedule": meta.get("schedule", "parallel" if meta["speculate"] else "serial"),
        "launch_delay_ms": meta.get("launch_delay_ms", 0),
        "l3_requests": sum(r["level"] == 3 for r in of("plan_start")),
        "reused": bool(of("reuse_preplan")),
        "focus_ms": round(
            of("handback")[0]["timestamp_ms"] - of("begin")[0]["timestamp_ms"], 2
        )
        if of("handback")
        else None,
        "stop_ms": [
            round(r["stopped_ms"] - r["received_ms"], 3) for r in of("stopped")
        ],
    }
    return result


def verify(root):
    result = measure(root)
    (root / "verdict.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return result
