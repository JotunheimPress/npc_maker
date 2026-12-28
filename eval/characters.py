"""Compare what Create with AI makes of the same characters before and after a change (CHARACTER_BASIS_PLAN.md S-5).

    .venv/bin/python eval/characters.py --repo . --out eval/results/new.jsonl --runs 2
    .venv/bin/python eval/characters.py --compare eval/results/old.jsonl eval/results/new.jsonl > eval/results/page.md

It runs the real asking and deciding steps of the checkout in `--repo` on the model at KOBOLD_URL (default
http://localhost:5001), about 100 s a character: run it by hand, with nothing else using the model. It touches no
project and saves no NPC. See eval/README.md for what the counts mean, and what they don't.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def words(fields: dict, key: str = "") -> str:
    """The text of one field, or of all of them, a line each."""
    out = []
    for k, v in fields.items():
        if not key or k == key:
            out += v if isinstance(v, list) else [str(v)]
    return "\n".join(out)


def judge(fields: dict, facts: list) -> dict:
    """Each fact as right, wrong or not said. Wrong wins: a text that says both contradicts itself."""
    out = {}
    for f in facts:
        text = words(fields, f.get("field", ""))
        hit = f.get("wrong") and re.search(f["wrong"], text, re.I)
        out[f["fact"]] = (f"wrong: “{hit[0]}”" if hit else
                          "right" if f.get("right") and re.search(f["right"], text, re.I) else "not said")
    return out


def _too_long(kind, answer: dict | None) -> int:
    """Values in one answer that were over their field's limit, so they were cut."""
    got = (answer or {}).get("set") if isinstance((answer or {}).get("set"), dict) else answer
    n = 0
    for key, v in (got or {}).items():
        a = kind.named(key)
        if a is not None:
            n += any(len(" ".join(str(x).split())) > a.max_chars for x in (v if isinstance(v, list) else [v]))
    return n


async def one(creator, kind, model, who: dict, run: int) -> dict:
    """One character with everything but the name and role left to the AI."""
    calls: list = []
    ask_model = model.generate_answer

    class Seeded:
        async def generate_answer(self, prompt, params):
            began = time.monotonic()
            answer = await ask_model(prompt, {**params, "seed": 1000 * (run + 1) + len(calls)})
            got = creator.parse_json(answer)
            calls.append({"seconds": round(time.monotonic() - began, 1), "readable": got is not None,
                          "cut": _too_long(kind, got)})
            return answer

    seeded, iv = Seeded(), creator.start("character", who["name"])
    for k in ("basis", "work", "moment", "changes"):
        if k in type(iv).model_fields and who.get(k):       # an older checkout has no basis: it runs without
            setattr(iv, k, who[k])
    for k in ("name", "role"):
        creator.set_value(iv, kind.aspect(k), who[k], "yours")
    turn = await creator.ask(seeded, iv, kind, kind.aspect("personality"))

    def still(required):
        return [a for a in kind.aspects if a.required == required and a.invent and iv.aspects[a.key].status == "open"]
    for required in (True, False):
        group = still(required)
        for i in range(0, len(group), creator.DECIDE_GROUP):
            await creator.decide(seeded, iv, kind, group[i:i + creator.DECIDE_GROUP])
        if required and still(True):
            await creator.decide(seeded, iv, kind, still(True))        # as creator.generate's second try
    fields = {k: st.value for k, st in iv.aspects.items() if st.status == "ai"}
    return {"name": who["name"], "run": run, "question": turn.text, "options": turn.options, "fields": fields,
            "open": [a.key for r in (True, False) for a in still(r)], "facts": judge(fields, who.get("facts") or []),
            "calls": calls}


class _Tokens(logging.Handler):
    """The token counts npc_maker logs for each model call."""
    def __init__(self):
        super().__init__()
        self.read = self.written = 0

    def emit(self, record):
        if str(record.msg).startswith("model call") and isinstance(record.args, tuple) and len(record.args) > 2:
            self.read += record.args[1] or 0
            self.written += record.args[2] or 0


async def run_all(repo: Path, people: list, runs: int, out: Path, model=None) -> int:
    """Every character `runs` times, a line each as it is done, so a stop keeps what there is. 0, or 1 if stopped."""
    from services import creator, creator_kinds
    from services.kobold import KoboldClient
    model = model or KoboldClient(os.environ.get("KOBOLD_URL", "http://localhost:5001"))
    log, tokens = logging.getLogger("npc_maker.model_calls"), _Tokens()
    log.addHandler(tokens)
    log.setLevel(logging.INFO)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with out.open("w", encoding="utf-8") as f:
            for run in range(runs):
                for who in people:
                    tokens.read = tokens.written = 0
                    try:
                        row = await one(creator, creator_kinds.CHARACTER, model, who, run)
                    except creator.CreatorError as exc:
                        print(f"stopped at {who['name']}, run {run + 1}: {exc}. {out} has the ones before it.",
                              file=sys.stderr)
                        return 1
                    row["tokens"] = {"read": tokens.read, "written": tokens.written}
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    f.flush()
                    print(f"{who['name']}, run {run + 1}: {sum(c['seconds'] for c in row['calls']):.0f} s",
                          file=sys.stderr)
    finally:
        log.removeHandler(tokens)
    return 0


def _rows(path) -> list:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def _cell(text) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def compare(a, b) -> str:
    """One Markdown page: the counts, each fact, then every field side by side for a person to read."""
    sides = [(Path(a).stem, _rows(a)), (Path(b).stem, _rows(b))]
    if sides[0][0] == sides[1][0]:
        sides = [(str(p), rows) for p, (_, rows) in zip((a, b), sides)]
    names = list(dict.fromkeys(r["name"] for _, rows in sides for r in rows))
    head = "| | " + " | ".join(_cell(s) for s, _ in sides) + " |\n|---|---|---|\n"
    out = ["# Characters, side by side\n", "A pattern found or not found is not a verdict: read the texts. With few runs, "
           "a difference may be chance.\n"]

    def count(rows, state):
        return sum(v.startswith(state) for r in rows for v in r["facts"].values())

    def per(rows, total):
        return f"{total / len(rows):.0f}" if rows else "-"
    lines = [("Characters made", lambda r: len(r)), ("Facts right", lambda r: count(r, "right")),
             ("Facts wrong", lambda r: count(r, "wrong")), ("Facts not said", lambda r: count(r, "not said")),
             ("Unreadable answers", lambda r: sum(not c["readable"] for x in r for c in x["calls"])),
             ("Fields left open", lambda r: sum(len(x["open"]) for x in r)),
             ("Values cut short", lambda r: sum(c["cut"] for x in r for c in x["calls"])),
             ("Seconds a character", lambda r: per(r, sum(c["seconds"] for x in r for c in x["calls"]))),
             ("Tokens read a character", lambda r: per(r, sum(x["tokens"]["read"] for x in r))),
             ("Tokens written a character", lambda r: per(r, sum(x["tokens"]["written"] for x in r)))]
    out.append(head + "".join(f"| {label} | " + " | ".join(str(f(rows)) for _, rows in sides) + " |\n"
                              for label, f in lines))
    for name in names:
        mine = [[r for r in rows if r["name"] == name] for _, rows in sides]
        out.append(f"## {name}\n")
        facts = list(dict.fromkeys(k for rows in mine for r in rows for k in r["facts"]))
        if facts:
            out.append(head + "".join(f"| {_cell(k)} | " + " | ".join(
                _cell("; ".join(r["facts"].get(k, "-") for r in rows)) for rows in mine) + " |\n" for k in facts))
        for i in range(max(map(len, mine))):
            pair = [rows[i] if i < len(rows) else None for rows in mine]
            keys = list(dict.fromkeys(k for r in pair if r for k in r["fields"]))
            out.append(f"### Run {i + 1}\n\n" + head + "".join(f"| {k} | " + " | ".join(
                _cell(words(r["fields"], k).replace("\n", " / ")) if r else "" for r in pair) + " |\n" for k in keys))
    return "\n".join(out)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--compare", nargs=2, metavar=("A", "B"), help="two result files: print them side by side")
    p.add_argument("--repo", default=str(HERE.parent), help="the checkout to try")
    p.add_argument("--out", help="where the results go, a line of JSON each")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--extra", help="more characters, in a file like characters.json")
    p.add_argument("--only", help="just these names, comma separated")
    a = p.parse_args(argv)
    if a.compare:
        print(compare(*a.compare))
        return 0
    if not a.out or a.runs < 1:
        p.error("--out and at least one run")
    people = json.loads((HERE / "characters.json").read_text(encoding="utf-8"))
    people += json.loads(Path(a.extra).read_text(encoding="utf-8")) if a.extra else []
    if a.only:
        wanted = [x.strip().lower() for x in a.only.split(",")]
        people = [w for w in people if w["name"].lower() in wanted]
        if not people:
            p.error("no such character")
    repo, out = Path(a.repo).resolve(), Path(a.out).resolve()
    with tempfile.TemporaryDirectory(prefix="npc-eval-") as data:
        os.environ["PANTHEON_DATA_DIR"] = data             # never a real library
        os.chdir(repo)
        sys.path[0] = str(repo)
        return asyncio.run(run_all(repo, people, a.runs, out))


if __name__ == "__main__":
    raise SystemExit(main())
