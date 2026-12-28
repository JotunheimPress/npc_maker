"""eval/characters.py on a fake model (CHARACTER_BASIS_PLAN.md S-5): it finds a planted wrong fact and a cut value."""
import asyncio
import importlib.util
import json
import re
from pathlib import Path

from services.kobold import ModelUnreachable

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("eval_characters", ROOT / "eval" / "characters.py")
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)
PEOPLE = json.loads((ROOT / "eval" / "characters.json").read_text())
CORWIN = next(p for p in PEOPLE if p["name"] == "Corwin")
SAID = {"appearance": "Tall, with green eyes and a scar on his cheek.", "personality": "Wry. " * 400, "speech": "Dry.",
        "goals": ["The throne"], "first_line": "Yes?", "people": ["Random - brother - fond"]}


class Model:
    def __init__(self, stop_after=10 ** 6):
        self.sent, self.stop_after = [], stop_after

    async def generate_answer(self, prompt, params):
        if len(self.sent) >= self.stop_after:
            raise ModelUnreachable("down")
        self.sent.append((prompt, params))
        return json.dumps({"set": SAID}) if "left these to you" in prompt else "not JSON"


def _run(tmp_path, name, people, runs=1, model=None):
    model = model or Model()
    return asyncio.run(ev.run_all(ROOT, people, runs, tmp_path / name, model)), tmp_path / name, model


def test_it_finds_a_wrong_fact_and_a_cut_value(tmp_path):
    code, out, model = _run(tmp_path, "a.jsonl", [CORWIN])
    row, = [json.loads(x) for x in out.read_text().splitlines()]
    assert code == 0 and row["facts"]["green eyes"] == "right" and row["facts"]["Random is his brother"] == "right"
    assert row["facts"]["no scar on his face"] == "wrong: “scar”" and row["facts"]["he lost his memory"] == "not said"
    assert sum(c["cut"] for c in row["calls"]) >= 1 and not row["calls"][0]["readable"]
    assert any("Point in the story: just after he escapes" in p for p, _ in model.sent)
    page = ev.compare(out, out)
    assert "| Facts wrong | 1 | 1 |" in page and "## Corwin" in page and "scar on his cheek" in page


def test_the_same_seeds_each_time_and_other_ones_each_run(tmp_path):
    seeds = [[p["seed"] for _, p in _run(tmp_path, n, [CORWIN], 2)[2].sent] for n in ("a", "b")]
    assert seeds[0] == seeds[1] and len(set(seeds[0])) == len(seeds[0])


def test_a_model_that_stops_answering_keeps_what_was_made(tmp_path):
    calls = len(_run(tmp_path, "one", [CORWIN])[2].sent)
    code, out, _ = _run(tmp_path, "a", [CORWIN, CORWIN], model=Model(stop_after=calls + 1))
    assert code == 1 and len(out.read_text().splitlines()) == 1


def test_every_fact_says_where_it_is_from_and_its_patterns_work():
    assert [p["name"] for p in PEOPLE if p["basis"] == "original"] == ["Tamsin Orrel"]
    for p in PEOPLE:
        assert p["basis"] == "original" or p["work"]
        for f in p["facts"]:
            assert f["from"] and (f.get("right") or f.get("wrong")), f
            for k in ("right", "wrong"):
                re.compile(f.get(k) or "")
