"""Keep action labels from the controller distinct from a later visual review."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from recorder.duplex_media import write_json
from recorder.evidence import load, require

TAGS = {
    "grounding",
    "missed_step",
    "application_knowledge",
    "loop",
    "lost_context",
    "environment",
}


def template(item):
    return {
        "trajectory_id": item["trajectory_id"],
        "evidence_sha256": item["capture"]["evidence_sha256"],
        "source": item["capture"]["annotation_source"] or "visual_review",
        "consistent": None,
        "loop_free": None,
        "recovered": None,
        "failure_tags": [],
        "steps": [
            {k: s[k] for k in ("step_idx", "reasoning", "step_confidence")}
            for s in item["steps"]
        ],
    }


def annotate(item, review):
    blank = template(item)
    require(
        set(review) == set(blank)
        and all(
            review[k] == blank[k]
            for k in ("trajectory_id", "evidence_sha256", "source")
        ),
        "wrong review binding",
    )
    require(
        all(type(review[k]) is bool for k in ("consistent", "loop_free", "recovered"))
        and isinstance(review["failure_tags"], list)
        and set(review["failure_tags"]) <= TAGS
        and len(review["steps"]) == len(item["steps"]) > 0,
        "incomplete review",
    )
    for s, label in zip(item["steps"], review["steps"], strict=True):
        score = label["step_confidence"]
        note = label["reasoning"]
        require(
            set(label) == {"step_idx", "step_confidence", "reasoning"}
            and type(label["step_idx"]) is int
            and label["step_idx"] == s["step_idx"]
            and type(score) in (int, float)
            and 0 <= score <= 1
            and isinstance(note, str)
            and 1 <= len(note.strip()) <= 240
            and note.isprintable(),
            "expected a short action label and a confidence from 0 to 1",
        )
        if s["reasoning"] is not None:
            require(
                (s["reasoning"], s["step_confidence"]) == (note, score),
                "cannot overwrite live annotations",
            )
        s.update(label)
    capture = item["capture"]
    capture["annotation_source"] = review["source"]
    verdict = item["verifier"]
    verdict["failure_tags"] = review["failure_tags"]
    verdict["min_step_confidence"] = low = min(
        s["step_confidence"] for s in item["steps"]
    )
    verdict["review"] = {k: review[k] for k in ("consistent", "loop_free", "recovered")}
    if (
        verdict["passed"]
        and verdict["rechecked"]
        and review["consistent"]
        and review["loop_free"]
    ):
        if low >= 0.90 and not review["recovered"] and not review["failure_tags"]:
            verdict["tier"] = "A"
        elif 0.6 <= low <= 0.90 and review["recovered"] and review["failure_tags"]:
            verdict["tier"] = "B"


def apply_review(root, path):
    from recorder.trajectory import build, verify

    prior = verify(root)
    require(not (root / "step_review.json").exists(), "already reviewed")
    review = json.loads(path.read_text("utf8"))
    item = build(root, review)
    require(
        prior["capture"]["evidence_sha256"] == item["capture"]["evidence_sha256"],
        "source changed",
    )
    with TemporaryDirectory(dir=root) as folder:
        temp = Path(folder) / "trajectory.json"
        write_json(temp, item)
        write_json(root / "step_review.json", review)
        temp.replace(root / "trajectory.json")
    return verify(root)


def group(items):
    """C/D are group observations, never guessed from a single unsuccessful run."""
    require(
        len(items) == 8
        and len({i["trajectory_id"] for i in items}) == 8
        and len({i["capture"]["evidence_sha256"] for i in items}) == 8
        and all(i["verifier"]["rechecked"] for i in items),
        "expected eight distinct verified attempts",
    )
    conditions = {
        (
            i["capture"]["task"],
            i["capture"]["case"],
            i["capture"]["platform"],
            i["capture"]["profile"],
            i["goal"],
            tuple(g["goal"] for g in i["goal_updates"]),
        )
        for i in items
    }
    require(len(conditions) == 1, "mixed tasks or goal changes")
    successes = sum(i["verifier"]["passed"] for i in items)
    faults = all("environment" in i["verifier"]["failure_tags"] for i in items)
    tier = (
        "C"
        if 0.15 <= successes / 8 <= 0.80
        else "D"
        if successes == 0 and faults
        else None
    )
    return {
        "successes": successes,
        "attempts": 8,
        "fraction": successes / 8,
        "group_tier": tier,
        "trajectories": [i["trajectory_id"] for i in items],
    }


if __name__ == "__main__":
    from recorder.trajectory import verify

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("episodes", type=Path, nargs=8)
    args = parser.parse_args()
    histories = [load(p, "manifest.json") for p in args.episodes]
    require(
        len(
            {
                tuple(
                    m.get(k)
                    for k in (
                        "seed",
                        "driver",
                        "model",
                        "reviewer",
                        "decoding",
                        "presentation",
                        "revision",
                    )
                )
                for m in histories
            }
        )
        == 1,
        "different sampling conditions",
    )
    print(json.dumps(group([verify(p) for p in args.episodes]), indent=2))
