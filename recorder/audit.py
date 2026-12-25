"""Bind policy decisions, observations, the supervisor's audit and actual input."""

import re
from hashlib import sha256
from io import BytesIO

from adapters.audited_linux import OBS_BYTES, PROFILE, expected, packet, policy_hash
from inference.action_dsl import parse_line
from recorder.evidence import asset, require


def proof_valid(proof, command):
    require(
        proof["command"] == command
        and all(
            re.fullmatch(r"[0-9a-f]{64}", proof[k])
            for k in ("binary_sha256", "input_sha256")
        ),
        "audit binding",
    )
    audit = proof["audit"]
    require(
        type(audit["reads"]) is int
        and 0 < audit["reads"] <= OBS_BYTES
        and audit
        == {
            "stdin_bytes": OBS_BYTES,
            "stdout_bytes": len(command.encode()) + 1,
            "reads": audit["reads"],
            "writes": 1,
            "exit": 0,
            "process": 0,
            "file": 0,
            "network": 0,
        },
        "incomplete policy trace",
    )


def check_archived_group(samples, archive):
    case = "normal" if len(samples) == 5 else "change"
    commands = expected(case)
    require(len(commands) == len(samples), "missing audited actions")
    for i, (sample, command) in enumerate(zip(samples, commands, strict=True)):
        proof = sample["proof"]
        proof_valid(proof, command)
        changed = case == "change" and i >= 4
        image = BytesIO(archive.read(sample["input"]["image"]))
        require(
            sha256(packet(image, i, int(changed))).hexdigest() == proof["input_sha256"],
            "archived observation mismatch",
        )
        candidate = parse_line(command)
        action = sample["label"]["actions"][0]
        value = (
            list(candidate.value)
            if isinstance(candidate.value, tuple)
            else candidate.value
        )
        require(
            sample["chunk_id"] == i + 1
            and action["op"] == candidate.op
            and action["value"] == value
            and proof["binary_sha256"] == samples[0]["proof"]["binary_sha256"],
            "unexpected archived action",
        )


def validate_audit(root, meta, rows):
    profile = policy_hash()
    require(
        meta["task"] == "quote"
        and meta["platform"] == "Linux"
        and meta["mode"] == "gui_only"
        and meta.get("profile") == PROFILE
        and meta.get("policy_hash") == profile
        and meta.get("audio_tracks") == []
        and meta["reset_scope"] == "fresh_context"
        and meta["adapter"] == "chromium-headless"
        and meta.get("record_video") is True,
        "unsupported or modified policy",
    )
    probes = [r for r in rows if r["type"] == "audit_probe"]
    require(
        len(probes) == 1
        and probes[0]["blocked"] == ["execve", "access", "socket"]
        and probes[0]["source"] == "system"
        and probes[0]["policy_hash"] == profile,
        "missing permission tests",
    )
    plan = expected(meta["case"])
    proofs = [r for r in rows if r["type"] == "policy_audit"]
    actions = [r for r in rows if r["type"] == "dispatch"]
    require(len(actions) == len(proofs) == len(plan), "missing policy decision")
    frames = {r["frame_id"]: r for r in rows if r["type"] == "frame"}
    mapping = {}
    previous = probes[0]["seq"]
    for i, (decision, action, cmd) in enumerate(
        zip(proofs, actions, plan, strict=True)
    ):
        fid = action["frame_id"]
        proof = decision["proof"]
        proof_valid(proof, cmd)
        changed = meta["case"] == "change" and i >= 4
        require(
            previous < decision["seq"] < action["seq"]
            and frames[fid]["seq"] < decision["seq"]
            and decision["source"] == "system"
            and decision["policy_hash"] == profile
            and decision["episode_id"] == meta["episode_id"]
            and decision["frame_id"] == fid
            and decision["plan_id"] == action["plan_id"] == 1 + int(changed)
            and decision["accepted"] == i
            and action["chunk_id"] == i + 1
            and action["slice_id"] == 0
            and proof["binary_sha256"] == meta["binary_sha256"],
            "policy and action context differ",
        )
        raw = packet(asset(root, frames[fid]["path"]), i, int(changed))
        require(
            proof["input_sha256"] == sha256(raw).hexdigest(),
            "policy observation mismatch",
        )
        candidate = parse_line(cmd)
        want = (
            list(candidate.value)
            if isinstance(candidate.value, tuple)
            else candidate.value
        )
        require(
            action["op"] == candidate.op and action["value"] == want,
            "unapproved action",
        )
        mapping[i + 1] = proof
        previous = action["seq"]
    return mapping
