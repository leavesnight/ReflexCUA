"""Project guest log times onto the host clock without editing the source."""

import argparse
import json
from pathlib import Path

from realtime.clock import Ping, estimate


def align(episode, record, limit_ms=5):
    if (
        record["version"] != 1
        or record["direction"] != "guest_to_host"
        or record["clock"] != "perf_counter_ns"
    ):
        raise ValueError("unsupported clock mapping")
    if not 5 <= len(record["samples"]) <= 512 or not 0 < limit_ms <= 100:
        raise ValueError("invalid alignment parameters")
    mapping = estimate([Ping(**r) for r in record["samples"]])
    clock = json.loads((episode / "clock.json").read_text("utf8"))
    if clock["clock"] != record["clock"] or clock["version"] != record["version"]:
        raise ValueError("incompatible clocks")
    with (episode / "events.jsonl").open(encoding="utf8") as stream:
        for i, line in enumerate(stream, 1):
            event = json.loads(line)
            if event["seq"] != i:
                raise ValueError("event gap")
            stamp = event["timestamp_ms"]
            guest = clock["origin_ns"] + round(stamp * 1e6)
            host = mapping.to_host(guest, limit_ms=limit_ms)
            yield {
                "seq": i,
                "timestamp_ms": stamp,
                "guest_ns": guest,
                "host_ns": host,
                "aligned": host is not None,
                "error_ms": mapping.error_ms,
                "version": record["version"],
            }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("episode", type=Path)
    parser.add_argument("mapping", type=Path)
    parser.add_argument("--limit-ms", type=float, default=5)
    args = parser.parse_args()
    record = json.loads(args.mapping.read_text("utf8"))
    for item in align(args.episode, record, args.limit_ms):
        print(json.dumps(item))
