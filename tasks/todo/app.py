"""A hash-pinned third-party task surface and read-only end-of-turn verification."""

import hashlib
import json
import random
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

from adapters.browser import SIZE, Browser
from core.action_chunk import ActionPolicy

REF = "7c64d8f4cdbd1f42e96b7cdbdc23821c6f2667d6"
TURN_LIMIT = 18
UPSTREAM = f"https://raw.githubusercontent.com/tastejs/todomvc/{REF}/examples/javascript-es5/dist"
CACHE = Path(__file__).resolve().parents[2] / ".local-tools" / "todomvc-es5"
DIGESTS = {
    "app.js": "9290627e7bdfee646075b232f400a297676ebbcdb7de5dfe315e42d5668fec26",
    "base.css": "5c67ddc771b558bc07b58695c9c4b7f663d2ba813edb4810341799c47ba0822d",
    "base.js": "84090789021f5f8206800503e18adbc38b5fddbfb0a84bfe36e86e683da60c20",
    "controller.js": "96ee4d40995a3fb3d1928eb1d25ab3f66dca64036609bc9f44d9c4f973c205f6",
    "helpers.js": "34db108cf9cc1399c83add4c09bd5e51f9978626e7a486d76b98097c59fcc1c8",
    "index.css": "9744ab180420e503eaa7e0c69c2a9a283ef68d99f9678cbb8167a7476aa2f04a",
    "index.html": "fa135782c7bd9bca4eac3a665759c0698d3829b2f97b99fdc26761ee7084ecd5",
    "model.js": "7f3dd8368e8b1aded3c004a8fe86b7594d43495aec2fa4f0a5b3933f98654ff1",
    "store.js": "0bc9d37949d094d104a5a0050f68a0b20d2a2b536d5c31fac70c95185ff08303",
    "template.js": "bbb8b7acefebb215f23e9d3e1d9e5c3b3197382b5ddf4218e86a83842b3ed447",
    "view.js": "0d731d4ef1f4af7a570f82418fd698f26aba516d52c40dc0ca2a6a47dd81a977",
}

TITLES = (
    "Test audio",
    "Check lights",
    "Render map",
    "Send draft",
    "Review poster",
    "Pack cables",
    "Book studio",
    "Export clip",
    "Label photos",
    "Print agenda",
    "Review notes",
    "Scan sketch",
)


def checked(name, data):
    if hashlib.sha256(data).hexdigest() != DIGESTS[name]:
        raise ValueError(f"Unexpected TodoMVC asset {name}")
    return data


def prepare(cache=CACHE):
    """Explicit download step. All execution paths work offline after this."""
    cache.mkdir(parents=True, exist_ok=True)
    for name in DIGESTS:
        path = cache / name
        if path.exists():
            checked(name, path.read_bytes())
            continue
        with urlopen(f"{UPSTREAM}/{name}", timeout=30) as reply:
            data = checked(name, reply.read(128 * 1024))
        with path.open("xb") as f:
            f.write(data)
    return REF


@contextmanager
def application(cache=CACHE):
    with tempfile.TemporaryDirectory(prefix="reflex-todo-") as temp:
        root = Path(temp)
        for name in DIGESTS:
            (root / name).write_bytes(checked(name, (cache / name).read_bytes()))
        yield (root / "index.html").as_uri()


class TodoBrowser(Browser):
    def guard(self):
        if (
            not self.url.startswith("file:")
            or self.page.is_closed()
            or self.page.url
            not in {
                self.url + suffix for suffix in ("", "#/", "#/active", "#/completed")
            }
            or len(self.page.context.pages) != 1
            or self.page.viewport_size != SIZE
        ):
            raise RuntimeError("TodoMVC surface changed")


def scenario(seed):
    if type(seed) is not int or not 0 <= seed < 2**31:
        raise ValueError("seed out of range")
    rng = random.Random(seed)
    titles = rng.sample(TITLES, 3)
    first, second = rng.sample(titles, 2)
    turns = []
    for i, target in enumerate((first, second)):
        intro = (
            "Create these three to-dos in order"
            if not i
            else "Change of plan. Keep these three to-dos in order"
        )
        goal = (
            f"{intro}: {json.dumps(titles)}. Only {json.dumps(target)} should be completed. "
            "The other two must be active. Show All, with no extra items and an empty input."
        )
        turns.append({"goal": goal, "items": [[t, t == target] for t in titles]})
    return turns


def policy(seed):
    return ActionPolicy(
        tuple(sorted(t for t, _ in scenario(seed)[0]["items"])),
        ("Tab", "Shift+Tab", "Control+a", "Enter", "Escape"),
        quote_digits=False,
    )


async def receipt(session, page):
    """Read visible controls after revoking control. Never sent to the planner."""
    if not session.ex.stop.is_set() or session.ex.held or session.ex.in_flight:
        raise RuntimeError("pending input")
    session.ex.adapter.guard()
    rows = page.locator(".todo-list li:visible")
    items = []
    for row in await rows.all():
        title = await row.locator("label").inner_text(timeout=2000)
        done = await row.locator("input.toggle").is_checked(timeout=2000)
        items.append([title, done])
    return {
        "items": items,
        "all": await page.locator('.filters a.selected[href="#/"]:visible').count()
        == 1,
        "draft": await page.locator(".new-todo").input_value(timeout=2000),
        "editing": bool(await page.locator(".edit:visible").count()),
    }


def assess(actual, target):
    return (
        actual.get("items") == target["items"]
        and all(type(item[1]) is bool for item in actual["items"])
        and actual.get("all") is True
        and actual.get("draft") == ""
        and actual.get("editing") is False
    )


if __name__ == "__main__":
    print(prepare())
