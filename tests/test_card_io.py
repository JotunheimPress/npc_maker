"""npc_maker's own card fields through the card spec (card_io)."""
from models.schema import CharacterCard



def test_the_card_s_own_fields_survive_every_export():
    """appearance and pronouns aren't in the V2/V3 spec: they travel in extensions.whimsy (2026-12-03)."""
    from services import card_io as cio
    card = CharacterCard(name="Tomas Pell", appearance="big ears, cracked voice", pronouns="he/him",
                         power_dynamic=-20.0, extensions={"whimsy": {"secret_ids": ["s1"]}})
    for v in (2, 3):
        back = cio.card_from_spec(cio.card_to_spec(card, v))
        assert (back.appearance, back.pronouns, back.power_dynamic) == ("big ears, cracked voice", "he/him", -20.0)
        assert back.extensions == {"whimsy": {"secret_ids": ["s1"]}}
    back = cio.import_card_bytes(cio.export_card_png(card, version=3), "tomas.png")
    assert back.appearance == "big ears, cracked voice" and back.pronouns == "he/him"
    assert card.extensions == {"whimsy": {"secret_ids": ["s1"]}}                     # the card itself unchanged
    plain = cio.card_to_spec(CharacterCard(name="Plain"), 2)["data"]["extensions"]
    assert "whimsy" not in plain                                                     # defaults aren't written


def test_an_imported_card_s_own_fields_are_checked():
    """Review: these come from untrusted files now. Text is capped, numbers kept in range, odd shapes dropped."""
    from services import card_io as cio
    spec = {"data": {"name": "Odd", "extensions": {"whimsy": {
        "appearance": "x " * 2000, "pronouns": ["he", "him"], "power_dynamic": float("nan"),
        "social_acceptance": 1e308, "secret_ids": []}}}}
    card = cio.card_from_spec(spec)
    assert len(card.appearance) == 500 and card.pronouns == ""
    assert card.power_dynamic == 0.0 and card.social_acceptance == 100.0
    keep = CharacterCard(name="Other", appearance="tall", extensions={"whimsy": "v1"})
    assert cio.card_to_spec(keep)["data"]["extensions"]["whimsy"] == "v1"      # another app's value left alone
