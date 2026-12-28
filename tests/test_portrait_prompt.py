"""The portrait prompt compiler (N3_PLAN.md S-2, D-4, D-5).

    .venv/bin/python -m pytest -q tests/test_portrait_prompt.py
"""
from __future__ import annotations

import re

import pytest

import main
from models.schema import CharacterBook, CharacterCard, LorebookEntry
from services import portrait_prompt as pp
from services import portrait_templates as pt
from services.card_text import clean_look, look_of
from tests.test_api_v1 import _h, _problem, api, run, town  # noqa: F401 - fixtures
from tests.test_export_secrets import NARRATOR, SECRETS, UNDISCOVERED

LOOK = {"age": "about forty", "hair": "salt-grey braid", "eyes": "pale green eyes", "build": "wiry",
        "face": "sun-lined", "clothing": "an oilskin coat", "setting": "a lighthouse lamp room"}


def _card(**kw):
    base = dict(name="Mara Vell", pronouns="she/her", creator_notes="lighthouse keeper",
                appearance="weathered hands", personality="Wry and patient. Quick to laugh.",
                extensions={"pantheon": {"look": dict(LOOK)}})
    return CharacterCard(**{**base, **kw})


def _clean(text: str) -> None:
    assert "{{" not in text and "}}" not in text and "None" not in text and "null" not in text
    assert not re.search(r"[,.;:]\s*[,.;:]", text), text
    assert not re.search(r"\s[,.]", text), text
    for block in text.split("\n\n"):
        assert block[:1].isupper() and block.endswith("."), block


def test_the_same_card_and_template_give_the_same_text():
    a = pp.compile(_card(), pt.built_in())
    assert a == pp.compile(_card(), pt.built_in())
    assert a.positive.startswith("Cinematic photorealistic photography portrait of Mara Vell, a woman, about forty, "
                                 "lighthouse keeper.")
    for v in LOOK.values():
        assert v.lower() in a.positive.lower()
    assert "Wry and patient" in a.positive and "Quick to laugh" not in a.positive
    assert (a.width, a.height) == (896, 1152)
    _clean(a.positive)


@pytest.mark.parametrize("card", [
    CharacterCard(name=""),
    CharacterCard(name="Nobody", pronouns="", creator_notes="None", appearance="  ", personality="{{user}}.",
                  extensions={"pantheon": {"look": {"age": "null", "hair": "{{char}}", "eyes": "..", "face": ",,"}}}),
    CharacterCard(name="{{char}}", appearance="tall ,, thin..", personality="{{char}} is calm."),
])
def test_empty_fields_drop_their_phrase(card):
    for family in pt.FAMILIES:
        got = pp.compile(card, {**pt.built_in(), "model": pt.PROFILES[family]})
        _clean(got.positive)
        assert len(got.positive) <= pp.POSITIVE_MAX


def test_empty_style_and_card_still_read_cleanly():
    bare = {**pt.built_in(), "style": {}}
    _clean(pp.compile(CharacterCard(name=""), bare).positive)
    assert pp.compile(CharacterCard(name=""), bare).positive == "Single subject, no text, no watermark, no borders."


def test_the_npc_s_own_clothing_and_setting_win():
    own = pp.compile(_card(), pt.built_in()).positive
    assert "Wearing an oilskin coat." in own and "Set within a lighthouse lamp room." in own
    assert pt.built_in()["style"]["default_clothing"] not in own
    plain = pp.compile(_card(extensions={}), pt.built_in()).positive
    assert f"Wearing {pt.built_in()['style']['default_clothing']}." in plain


def test_negative_only_for_sdxl():
    assert pp.compile(_card(), {**pt.built_in(), "model": pt.PROFILES["sdxl"]}).negative == pt.SDXL_NEGATIVE
    for family in ("zimage", "flux2"):
        assert pp.compile(_card(), {**pt.built_in(), "model": pt.PROFILES[family]}).negative == ""


def test_a_long_card_stays_under_the_limit():
    long = "very " * 200 + "tall"
    got = pp.compile(_card(appearance=long, creator_notes=long,
                           extensions={"pantheon": {"look": {k: long for k in LOOK}}}), pt.built_in())
    assert len(got.positive) <= pp.POSITIVE_MAX
    assert got.positive.startswith("Cinematic") and got.positive.endswith("no borders.")


def test_secrets_never_reach_a_prompt():
    hidden = [*SECRETS, NARRATOR, UNDISCOVERED]
    entries = [LorebookEntry(keys=["k"], content=t, visibility="narrator") for t in hidden]
    card = _card(description=" ".join(hidden), scenario=NARRATOR, personality="Calm. " + " ".join(hidden),
                 mes_example=SECRETS[0], first_mes=SECRETS[1], character_book=CharacterBook(entries=entries),
                 extensions={"pantheon": {"look": dict(LOOK), "people": [{"name": "Tarn", "about": SECRETS[1]}]},
                             "whimsy": {"secret_ids": [e.id for e in entries]}})
    for family in pt.FAMILIES:
        text = pp.compile(card, {**pt.built_in(), "model": pt.PROFILES[family]}).positive
        for secret in hidden:
            assert secret not in text and secret.split()[-1] not in text


def test_looks_are_cleaned():
    assert clean_look({"age": " 40 ", "hair": "", "wings": "two", "eyes": "x" * 300}) == {"age": "40", "eyes": "x" * 200}
    assert clean_look("nope") == {}
    assert look_of(CharacterCard(name="x", extensions={"pantheon": "odd"})) == {}


def test_the_api_compiles_for_writers_only(api, town):
    t, pid, mara = town["tokens"], town["pid"], town["mara"]
    url = f"/api/v1/projects/{pid}/npcs/{mara}/portrait-prompt"
    got = api.post(url, headers=_h(t["editor"]))
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["template_id"] == pt.BUILT_IN_ID and body["family"] == "flux2" and body["negative"] == ""
    _clean(body["positive"])
    for who in ("tester", "viewer"):
        _problem(api.post(url, headers=_h(t[who])), 403, "forbidden")
    made = api.post(f"/api/v1/projects/{pid}/portrait-templates", headers=_h(t["owner"]),
                    json={**pt.built_in(), "name": "Quick", "model": pt.PROFILES["zimage"]}).json()
    other = api.post(url, headers=_h(t["owner"]), json={"template_id": made["id"]}).json()
    assert other["family"] == "zimage" and other["negative"] == "" and other["template_revision"] == 1
    _problem(api.post(url, headers=_h(t["owner"]), json={"template_id": "gone"}), 404, "not-found")
    _problem(api.post(f"/api/v1/projects/{pid}/npcs/nope/portrait-prompt", headers=_h(t["owner"])), 404, "not-found")


def test_the_studio_saves_looks_and_previews(town):
    from appcode.bff.studio import Studio
    s = Studio(_user=town["gale"].claims)
    loaded = run(s.load(town["pid"], town["mara"]))
    c = loaded["card"]
    fields = {k: c.get(k) for k in ("name", "pronouns", "creator_notes", "appearance", "personality")}
    saved = run(s.save(town["pid"], town["mara"], fields, revision=c["revision"], look={"hair": "red curls", "x": 1}))
    assert saved["ok"], saved
    assert run(s.load(town["pid"], town["mara"]))["card"]["look"] == {"hair": "red curls"}
    shown = run(s.portrait_prompt(town["pid"], fields, {"hair": "red curls"}))
    assert shown["ok"] and "Red curls." in shown["positive"]
    assert shown["template_id"] == pt.BUILT_IN_ID
    inked = run(s.portrait_prompt(town["pid"], fields, {"hair": "red curls"}, pt.SDXL_PRESET_ID))      # the style picked there
    assert inked["template_id"] == pt.SDXL_PRESET_ID and "ed curls" in inked["positive"], inked
    assert main  # the store is the test's in-memory one


def test_eyes_are_named_as_eyes():
    """S-8: "pale grey" alone read as nothing in particular; it is "pale grey eyes"."""
    from services.portrait_prompt import _eyes
    assert _eyes("pale grey") == "pale grey eyes"
    assert _eyes("one blue eye, one brown") == "one blue eye, one brown"
    assert _eyes("Green eyes, heavy-lidded") == "Green eyes, heavy-lidded" and _eyes("") == ""


# S-3 (PRESETS_PLAN.md D-5): the FLUX.2 and Z-Image prompts as master gave them before the SDXL layout.
BEFORE = {
    'flux2': 'Cinematic photorealistic photography portrait of Mara Vell, a woman, about forty, lighthouse keeper.\n\nWeathered hands. Wiry. Sun-lined. Salt-grey braid. Pale green eyes. Wry and patient.\n\nWearing an oilskin coat.\n\nSet within a lighthouse lamp room.\n\nWarm directional natural light, soft golden rim light, realistic shadows.\n\nHead-and-shoulders portrait, three-quarter portrait, authentic skin texture, individual hair strands, natural facial anatomy, subtle imperfections, intricate fabric embroidery.\n\nHistorical fantasy, dark academia, aristocratic elegance, restrained magical realism, antique gold, forest green, deep navy, black, warm earthy tones, 85mm lens, f/2.0 aperture.\n\nSingle subject, no text, no watermark, no borders.',
    'zimage': 'Cinematic photorealistic photography portrait of Mara Vell, a woman, about forty, lighthouse keeper.\n\nWeathered hands. Wiry. Sun-lined. Salt-grey braid. Pale green eyes. Wry and patient.\n\nWearing an oilskin coat.\n\nSet within a lighthouse lamp room.\n\nWarm directional natural light, soft golden rim light, realistic shadows.\n\nHead-and-shoulders portrait, three-quarter portrait, authentic skin texture, individual hair strands, natural facial anatomy, subtle imperfections, intricate fabric embroidery.\n\nHistorical fantasy, dark academia, aristocratic elegance, restrained magical realism, antique gold, forest green, deep navy, black, warm earthy tones, 85mm lens, f/2.0 aperture.\n\nSingle subject, no text, no watermark, no borders.',
}


@pytest.mark.parametrize("family", ["flux2", "zimage"])
def test_flux2_and_zimage_prompts_are_what_they_were(family):
    assert pp.compile(_card(), {**pt.built_in(), "model": pt.PROFILES[family]}).positive == BEFORE[family]


def _sdxl(card):
    return pp.compile(card, pt.presets()[pt.SDXL_PRESET_ID]).positive


def test_sdxl_puts_the_person_in_clip_s_first_chunk():
    text = _sdxl(_card())
    head = text.split("\n\n")[0]
    assert pp.estimate_tokens(head) <= pp.SDXL_FIRST_TOKENS
    for part in ("Mara Vell", "about forty", "salt-grey braid", "pale green eyes", "an oilskin coat"):
        assert part in head, part
    assert text.index("Mara Vell") < text.index("Cinematic photorealistic") < text.index("Warm directional")
    _clean(text)


def test_sdxl_cuts_long_looks_to_fit_and_keeps_identity_first():
    long = {**LOOK, "build": " ".join(["wiry"] * 45), "face": " ".join(["weathered"] * 45),
            "clothing": " ".join(["embroidered"] * 45)}
    head = _sdxl(_card(extensions={"pantheon": {"look": long}})).split("\n\n")[0]
    assert pp.estimate_tokens(head) <= pp.SDXL_FIRST_TOKENS
    for part in ("Mara Vell", "about forty", "salt-grey braid", "pale green eyes"):
        assert part in head, part
    assert "embroidered" not in head                       # clothing waits: the build and face came first


def test_sdxl_with_nothing_but_a_name_reads_cleanly():
    text = _sdxl(CharacterCard(name="Gull"))
    assert text.startswith("Portrait of Gull, wearing historical tailoring") and "None" not in text
    _clean(text)


def test_a_gm_s_edited_prompt_is_used_as_given(api, town, monkeypatch):
    from tests.test_portrait_jobs import _start, _wait, comfy as _comfy  # noqa: F401
    import httpx

    from services.comfy import ComfyClient
    from tests import fake_comfy_server as fake
    fake.STATE.reset()
    monkeypatch.setattr(main, "comfy_client",
                        lambda: ComfyClient("http://comfy.test", poll_s=0.01, transport=httpx.ASGITransport(app=fake.app)))
    run(main.set_default_portrait_template(town["pid"], pt.SDXL_PRESET_ID))
    job = _wait(api, town, _start(api, town, count=1, prompt="Mara at the lamp, rain on the glass").json()["id"])
    assert job["state"] == "done", job
    texts = [n["inputs"]["text_g"] for n in fake.STATE.graphs[-1].values() if "text_g" in n["inputs"]]
    assert "Mara at the lamp, rain on the glass" in texts


# --- Borders (BORDERS_AND_TASKS_PLAN.md S-1) ----------------------------------------------------------------------
def _bordered(tpl, **border):
    return pt.check({**tpl, "border": {"description": "a gilt-edged tarot card", **border}})


@pytest.mark.parametrize("pid", list(pt.presets()))
def test_no_border_compiles_as_before(pid):
    tpl = pt.presets()[pid]
    for empty in (None, {"description": "  ", "name": True}):
        doc = pt.check({**tpl, **({"border": empty} if empty else {})})
        assert "border" not in doc
        assert pp.compile(_card(), doc) == pp.compile(_card(), tpl)
    assert pp.compile(_card(), tpl).positive.endswith("no watermark, no borders.")


def test_a_border_is_drawn_and_the_band_only_with_a_name():
    with_name = pp.compile(_card(), _bordered(pt.built_in(), name=True, lettering="script"))
    assert "no borders" not in with_name.positive
    assert with_name.positive.endswith("framed by a gilt-edged tarot card, with a plain, empty band across the "
                                       "bottom of the frame. No text, no watermark.")
    assert with_name.border == {"description": "a gilt-edged tarot card", "name": True, "lettering": "script"}
    _clean(with_name.positive)
    plain = pp.compile(_card(), _bordered(pt.built_in()))
    assert "framed by a gilt-edged tarot card." in plain.positive and "band" not in plain.positive
    assert plain.border["name"] is False and plain.border["lettering"] == "roman"


def test_sdxl_loses_border_from_the_compiled_negative_only():
    tpl = _bordered(pt.presets()[pt.SDXL_PRESET_ID], name=True)
    c = pp.compile(_card(), tpl)
    assert "border" not in c.negative.lower() and "watermark" in c.negative and "text" in c.negative
    assert tpl["model"]["negative"].endswith("signature, border")
    assert pp.compile(_card(), pt.presets()[pt.SDXL_PRESET_ID]).negative.endswith("border")


@pytest.mark.parametrize("border, field", [({"description": "x", "lettering": "comic"}, "border.lettering"),
                                           ({"description": "x", "name": "yes"}, "border.name"),
                                           ({"description": "x" * 301}, "border.description"),
                                           ({"description": "x", "colour": "red"}, "border.colour")])
def test_a_bad_border_names_its_field(border, field):
    with pytest.raises(pt.TemplateError) as e:
        pt.check({**pt.built_in(), "border": border})
    assert e.value.field == field
