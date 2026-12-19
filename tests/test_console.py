"""The chat test console (N2_PLAN.md S-9, D-14): its prompt, its roles, and that it keeps nothing.
The model is stubbed: `chat_generate_stream` records what it was sent.

    .venv/bin/python -m pytest -q tests/test_console.py
"""
from __future__ import annotations

import json
import os

import pytest

import main
from appcode.bff.console import Console
from models.schema import CharacterBook, CharacterCard, LorebookEntry
from services import console
from tests.test_api_v1 import _h, _problem, api, town  # noqa: F401 - fixtures
from tests.test_export_secrets import NARRATOR, SECRETS, UNDISCOVERED

PERSONA = {"name": "Ada", "line": "A courier from the city"}


@pytest.fixture
def sent(monkeypatch):
    """What the model was asked, each time; it answers "Evening." in two pieces."""
    asked = []

    async def stream(messages, params):
        asked.append(messages)
        yield "Even"
        yield "ing."
    monkeypatch.setattr(main.kobold, "chat_generate_stream", stream)
    return asked


def _events(r) -> list:
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream"), (r.status_code, r.text)
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


def _chat(api, pid, npc, token, turns, persona=PERSONA):
    return api.post(f"/api/v1/projects/{pid}/npcs/{npc}/test-chat", headers=_h(token),
                    json={"persona": persona, "turns": turns})


def test_the_prompt_has_the_card_and_the_lore_the_talk_calls_up():
    card = CharacterCard(
        name="Mara Vell", description="Keeps the lamps of {{user}}'s harbour.", personality="Dry, patient",
        appearance="Grey coat", scenario="A storm is coming", mes_example="<START>{{char}}: Mind the steps.",
        extensions={"whimsy": {"speech_style": "Short sentences", "goals": ["Keep the light burning"]},
                    "pantheon": {"people": [{"name": "Jory Pike", "relation": "apprentice", "about": "clumsy"}]}},
        character_book=CharacterBook(entries=[
            LorebookEntry(keys=["lighthouse"], content="The lighthouse lens came from Tarn."),
            LorebookEntry(keys=["smuggler"], content="Smugglers use the north cove."),
            LorebookEntry(constant=True, content="The harbour floods at spring tide."),
            LorebookEntry(keys=["lighthouse"], content="Switched off.", enabled=False)]))
    msgs, dropped = console.messages(card, PERSONA, [{"role": "user", "text": "Tell me about the Lighthouse."}], 8192)
    system = msgs[0]["content"]
    for part in ("You are Mara Vell", "Keeps the lamps of Ada's harbour", "Dry, patient", "Grey coat",
                 "Short sentences", "Keep the light burning", "A storm is coming", "Jory Pike (apprentice): clumsy",
                 "The lighthouse lens came from Tarn.", "The harbour floods at spring tide.",
                 "Mara Vell: Mind the steps.", "You are talking with Ada: A courier from the city."):
        assert part in system, part
    assert "Smugglers" not in system and "Switched off" not in system
    assert msgs[-1] == {"role": "user", "content": "Tell me about the Lighthouse."} and dropped == 0


def test_the_oldest_turns_go_first_when_the_window_is_full():
    card = CharacterCard(name="Mara Vell", description="Keeps the lamps.")
    turns = []
    for i in range(40):
        turns += [{"role": "user", "text": f"question {i} " + "x" * 300}, {"role": "npc", "text": f"answer {i} " + "y" * 300}]
    turns.append({"role": "user", "text": "And now?"})
    msgs, dropped = console.messages(card, PERSONA, turns, 2048)
    assert dropped > 0 and msgs[-1]["content"] == "And now?"
    kept = [m["content"].split(" ")[1] for m in msgs[1:-1]]
    assert kept == sorted(kept, key=int) and kept[-1] == "39"            # the newest kept, in order
    assert sum(console.ctx.message_tokens(m) for m in msgs) + console.ctx.reply_reserve(console.REPLY_TOKENS) <= 2048


def test_a_tester_hears_no_secret_and_an_owner_does(api, town, sent):
    pid, mara, t = town["pid"], town["mara"], town["tokens"]
    turns = [{"role": "npc", "text": "Evening."}, {"role": "user", "text": "What happened to the Gull? Where is the key? Your father?"}]
    evs = _events(_chat(api, pid, mara, t["tester"], turns))
    assert evs[0] == {"dropped": 0} and "".join(e.get("text", "") for e in evs) == "Evening." and evs[-1] == {"done": True}
    text = json.dumps(sent[-1])
    for secret in (*SECRETS, NARRATOR, UNDISCOVERED, *town["ids"]):
        assert secret not in text, secret[:30]
    _events(_chat(api, pid, mara, t["owner"], turns))
    assert SECRETS[0] in json.dumps(sent[-1])                           # the owner tests with everything


def test_who_may_test(api, town, sent):
    pid, mara, t = town["pid"], town["mara"], town["tokens"]
    turns = [{"role": "user", "text": "Hello"}]
    for who in ("owner", "editor", "tester"):
        assert _events(_chat(api, pid, mara, t[who], turns))[-1] == {"done": True}, who
    _problem(_chat(api, pid, mara, t["viewer"], turns), 403, "forbidden")
    _problem(_chat(api, pid, mara, t["nobody"], turns), 404, "not-found")
    _problem(_chat(api, pid, "no-such-npc", t["owner"], turns), 404, "not-found")


@pytest.mark.parametrize("turns, persona", [
    ([], PERSONA), ([{"role": "npc", "text": "Hi"}], PERSONA), ([{"role": "god", "text": "Hi"}], PERSONA),
    ([{"role": "user", "text": "x" * 4001}], PERSONA), ([{"role": "user", "text": "Hi"}], {"name": "", "line": ""}),
])
def test_a_bad_conversation_is_a_400(api, town, sent, turns, persona):
    _problem(_chat(api, town["pid"], town["mara"], town["tokens"]["owner"], turns, persona), 400, "invalid-request")
    assert sent == []


def test_the_model_down_says_so(api, town, monkeypatch):
    from services.kobold import ModelUnreachable

    async def down(messages, params):
        raise ModelUnreachable("ConnectError")
        yield ""
    monkeypatch.setattr(main.kobold, "chat_generate_stream", down)
    evs = _events(_chat(api, town["pid"], town["mara"], town["tokens"]["owner"], [{"role": "user", "text": "Hi"}]))
    assert "the model can't be reached" in evs[-1]["error"]


def _everything_kept() -> tuple:
    st = main._store()
    files = sorted(os.path.relpath(os.path.join(d, f), main.DATA) for d, _, fs in os.walk(main.DATA) for f in fs)
    rows = {k: json.dumps(v, sort_keys=True, default=repr) for k, v in st._npcs.items()}
    return files, rows, dict(st._interviews), dict(st._sources), dict(st._manifests), dict(st._projects)


def test_it_keeps_nothing(api, town, sent):
    pid, mara = town["pid"], town["mara"]
    before = _everything_kept()
    _events(_chat(api, pid, mara, town["tokens"]["owner"], [{"role": "user", "text": "Hello"}]))

    async def page():
        return [ev async for ev in Console(_user=town["gale"].claims).reply(pid, mara, PERSONA,
                                                                         [{"role": "user", "text": "Hello"}])]
    import asyncio
    evs = asyncio.run(page())
    assert "".join(e.get("text", "") for e in evs) == "Evening." and evs[-1] == {"done": True}
    assert _everything_kept() == before and len(sent) == 2


def test_a_long_greeting_is_cut_not_refused(api, town, sent):
    turns = [{"role": "npc", "text": "Hail. " * 1500}, {"role": "user", "text": "Hello"}]
    evs = _events(_chat(api, town["pid"], town["mara"], town["tokens"]["owner"], turns))
    assert evs[-1] == {"done": True}
    assert len(sent[-1][1]["content"]) <= console.MAX_TURN_CHARS
