"""One candidate from a loopback-only, OpenAI-compatible streaming model."""

import asyncio
import json

import httpx

from inference.action_dsl import Decoder


async def _read(port, payload, policy):
    url = f"http://127.0.0.1:{port}/v1/chat/completions"
    decoder = Decoder(policy, max_lines=1)
    total = 0
    buf = b""
    try:
        async with (
            await asyncio.to_thread(
                httpx.AsyncClient, trust_env=False, follow_redirects=False, timeout=10
            ) as client,
            client.stream(
                "POST",
                url,
                json=payload,
                headers={"accept": "text/event-stream", "accept-encoding": "identity"},
            ) as resp,
        ):
            if (
                resp.status_code != 200
                or resp.headers.get("content-type", "").split(";")[0].strip()
                != "text/event-stream"
            ):
                raise ValueError("expected a streaming completion")
            async for fragment in resp.aiter_raw():
                total += len(fragment)
                if total > 131072:
                    raise ValueError("model response too large")
                buf += fragment
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.rstrip(b"\r")
                    if not line or line.startswith(b":"):
                        continue
                    if not line.startswith(b"data:"):
                        raise ValueError("unsupported stream event")
                    data = line[5:].strip()
                    if data == b"[DONE]":
                        raise ValueError("missing complete action")
                    obj = json.loads(data)
                    (choice,) = obj["choices"]
                    delta = choice["delta"]
                    if (
                        choice.get("index", 0) != 0
                        or choice.get("finish_reason") not in (None, "stop")
                        or not isinstance(delta, dict)
                        or delta.get("tool_calls")
                        or delta.get("function_call")
                        or delta.get("refusal")
                        or delta.get("role", "assistant") != "assistant"
                    ):
                        raise ValueError("unsupported completion")
                    token = delta.get("content")
                    if token is None:
                        continue
                    if type(token) is not str:
                        raise ValueError("invalid text fragment")
                    commands = decoder.feed(token.encode("utf8"))
                    if commands:
                        decoder.finish()
                        return commands[0][1]
    except (
        httpx.HTTPError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
    ) as exc:
        raise ValueError("bad loopback stream") from exc
    raise ValueError("truncated stream")


async def first_action(model, port, features, policy, *, stop=None, timeout=10):
    """The caller supplies immutable, non-sensitive visual features. Never executes."""
    if (
        not isinstance(model, str)
        or not model.strip()
        or len(model) > 200
        or type(port) is not int
        or not 1 <= port <= 65535
    ):
        raise ValueError("invalid model endpoint")
    if stop and stop.is_set():
        raise InterruptedError("revoked")
    payload = {
        "model": model,
        "stream": True,
        "temperature": 0,
        "max_tokens": 256,
        "messages": [
            {
                "role": "system",
                "content": "Choose one action from the provided visual candidates for the goal. "
                "Output exactly one listed instruction followed by a newline. No prose, tools or markdown. "
                "If no safe option, output END followed by a newline.",
            },
            {"role": "user", "content": json.dumps(features, ensure_ascii=False)},
        ],
    }
    async with asyncio.timeout(timeout):
        reading = asyncio.create_task(_read(port, payload, policy))
        watch = asyncio.create_task(stop.wait()) if stop else None
        tasks = [reading, watch] if watch else [reading]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if stop and stop.is_set():
                raise InterruptedError("revoked")
            return reading.result()
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
