"""generate_answer returns only the answer, whatever the model answers in, and asks in the
model's own chat template.

Every memory fold, fact extraction and classifier call goes through it. Models
that think anyway wrote reasoning plus a stray closing tag (or `</assistant>`),
and all of it was stored as memory. A hand-written ChatML turn made Cydonia carry
on the story instead of answering (#94).
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from services.kobold import KoboldClient  # noqa: E402


class _Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


class _Client:
    def __init__(self, content, used=5):
        self.content, self.used, self.sent = content, used, {}

    async def post(self, url, json):
        self.sent = {"url": url, "json": json}
        return _Resp({"choices": [{"message": {"role": "assistant", "content": self.content},
                                   "finish_reason": "length"}],
                      "usage": {"completion_tokens": self.used}})


def _ask(raw: str, params=None, used=5):
    k = KoboldClient("http://unused")
    fake = _Client(raw, used)
    k._client = fake
    k._client.is_closed = False
    out = asyncio.run(k.generate_answer_full("Summarize.", params or {"max_length": 50}))
    return out, fake.sent


def _answer(raw: str) -> str:
    return _ask(raw)[0][0]


def test_reasoning_before_a_stray_close_tag_is_not_returned():
    raw = "I should keep it terse. DO NOT record Mira's replies.\n\n</thought>\n\n- Jonah has a cat"
    assert _answer(raw) == "- Jonah has a cat"


def test_stray_end_of_turn_tag_is_removed():
    assert _answer("- Eli plays bass\n\n</assistant>") == "- Eli plays bass"


def test_plain_answer_unchanged():
    assert _answer("joy") == "joy"


def test_asks_through_the_chat_endpoint_in_the_models_template():
    _, sent = _ask("ok", {"max_length": 40, "temperature": 0.3, "stop_sequence": ["\n\n"],
                          "genkey": "pantheon-mem-x"})
    assert sent["url"].endswith("/v1/chat/completions")
    body = sent["json"]
    assert body["messages"] == [{"role": "user", "content": "Summarize."}]
    assert "<|im_start|>" not in str(body) and "<think>" not in str(body)
    assert body["max_tokens"] == 40 and "max_length" not in body
    assert body["stop"] == ["\n\n"] and "stop_sequence" not in body
    assert body["genkey"] == "pantheon-mem-x" and body["temperature"] == 0.3
    assert body["stream"] is False


def test_truncated_comes_from_tokens_used_not_finish_reason():
    # KoboldCPP says "length" even when a stop ended the reply early.
    assert _ask("short", {"max_length": 50}, used=5)[0][1] is False
    assert _ask("long", {"max_length": 50}, used=50)[0][1] is True


# --- one model job at a time (N2_PLAN.md D-13) ---------------------------------------------------
class _SlowClient:
    """Answers after a pause, and counts how many requests are in flight at once."""
    is_closed = False

    def __init__(self):
        self.active = self.most = 0

    async def post(self, url, json, **kw):
        self.active += 1
        self.most = max(self.most, self.active)
        await asyncio.sleep(0.02)
        self.active -= 1
        return _Resp({"choices": [{"message": {"content": "ok"}}], "usage": {"completion_tokens": 1},
                      "results": [{"text": "ok"}]})


def test_two_clients_never_ask_the_model_at_once():
    a, b = KoboldClient("http://unused"), KoboldClient("http://unused")
    shared = _SlowClient()
    a._client = b._client = shared

    async def many():
        return await asyncio.gather(*[k.generate_answer("Hi", {"max_length": 5}) for k in (a, b, a, b)],
                                    a.generate("Hi", {"max_length": 5}))
    assert asyncio.run(many()) == ["ok"] * 5
    assert shared.most == 1


def test_a_model_that_cant_be_reached_says_so():
    import httpx

    from services.kobold import ModelUnreachable

    class Down:
        is_closed = False

        async def post(self, url, json, **kw):
            raise httpx.ConnectError("refused")
    k = KoboldClient("http://unused")
    k._client = Down()
    try:
        asyncio.run(k.generate_answer("Hi", {"max_length": 5}))
    except ModelUnreachable as exc:
        assert "the model can't be reached" in str(exc)
    else:
        raise AssertionError("expected ModelUnreachable")


def test_each_call_logs_its_label_tokens_and_seconds(caplog):
    """Cast timing (2026-12-03): one line per model call says what it was for and where its time went."""
    import logging

    from services import kobold
    k = KoboldClient("http://unused")
    k._client = _Client('{"a": 1}', used=42)
    k._client.is_closed = False
    caplog.set_level(logging.INFO, logger="npc_maker.model_calls")
    mark = kobold.CALL_LABEL.set("digest 1/2")
    try:
        asyncio.run(k.generate_answer("hi", {"max_length": 900}))
    finally:
        kobold.CALL_LABEL.reset(mark)
    line = caplog.records[-1].getMessage()
    assert line.startswith("model call digest 1/2:") and "answer 42 tok of 900" in line and "ran " in line


def test_a_system_message_goes_first_and_is_not_a_sampler():
    _, sent = _ask("ok", {"max_length": 50, "system": "You design characters."})
    assert sent["json"]["messages"] == [{"role": "system", "content": "You design characters."},
                                        {"role": "user", "content": "Summarize."}]
    assert "system" not in sent["json"]
    assert [m["role"] for m in _ask("ok")[1]["json"]["messages"]] == ["user"]
