"""Read only RGB samples from the current screenshot."""

from math import dist


async def exact(scene, excluded):
    matches = [
        i
        for i, c in enumerate(scene.colors)
        if c == (40, 191, 167) and i not in excluded
    ]
    return matches[0] if len(matches) == 1 else None


async def nearest(scene, excluded):
    scores = sorted(
        (dist(c, (54, 183, 178)), i)
        for i, c in enumerate(scene.colors)
        if i not in excluded
    )
    if (
        scores
        and scores[0][0] < 36
        and (len(scores) == 1 or scores[1][0] - scores[0][0] > 4)
    ):
        return scores[0][1]
    return None


async def shape(scene, excluded):
    hits = [i for i, hit in enumerate(scene.crosses) if hit and i not in excluded]
    return hits[0] if len(hits) == 1 else None
