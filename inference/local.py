"""Optional loopback-only, OpenAI-compatible tile selection. No tools, no images."""

import asyncio
import http.client
import json


def parse(raw, excluded):
    try:
        choice = json.loads(raw)["choices"][0]
        if choice.get("finish_reason") not in (None, "stop") or choice["message"].get(
            "tool_calls"
        ):
            raise ValueError("incomplete or tool response")
        result = json.loads(choice["message"]["content"])
        if type(result) is not dict or set(result) != {"tile"}:
            raise ValueError("expected only tile")
        tile = result["tile"]
        if type(tile) is not int or not 0 <= tile < 8 or tile in excluded:
            raise ValueError("invalid tile")
        return tile
    except (KeyError, IndexError, TypeError, AttributeError) as error:
        raise ValueError("malformed completion") from error


def local_planner(model, port=8000):
    if not model.strip() or not 1 <= port <= 65535:
        raise ValueError("model or port")

    def request(scene, excluded):
        content = json.dumps(
            {
                "colors": scene.colors,
                "white_cross": scene.crosses,
                "excluded": sorted(excluded),
            }
        )
        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": 256,
            "messages": [
                {
                    "role": "system",
                    "content": 'Select the unique tile with white_cross true. Return only JSON {"tile":i}, zero based. Never choose excluded indices.',
                },
                {"role": "user", "content": content},
            ],
        }
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            conn.request(
                "POST",
                "/v1/chat/completions",
                json.dumps(payload),
                {"Content-Type": "application/json"},
            )
            reply = conn.getresponse()
            if reply.status != 200:
                raise ValueError("local inference unavailable")
            raw = reply.read(65537)
            if len(raw) > 65536:
                raise ValueError("completion too large")
            return parse(raw, excluded)
        except http.client.HTTPException as exc:
            raise ValueError("invalid HTTP response") from exc
        finally:
            conn.close()

    async def loopback(scene, excluded):
        return await asyncio.to_thread(request, scene, excluded)

    return loopback
