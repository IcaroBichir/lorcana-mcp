import pytest

from lorcana_mcp.names import name_key, split_compound_name, strip_promo_suffix


@pytest.mark.parametrize("a, b", [
    ("Héctor Rivera - Gone to Pieces", "Hector Rivera - Gone to Pieces"),
    ("Te Kā - Lava Monster", "Te Ka - Lava Monster"),
    ("Chien-Po - Snow Warrior", "Chien-Po  -  Snow Warrior"),
    ("Let It Go", "Let it Go"),
    ("Goofy – Musketeer", "goofy - musketeer"),
    ("Mamá Imelda\u2019s Blessing", "Mama Imelda's Blessing"),
    ("Poca\u00adhontas - Peacekeeper", "Pocahontas - Peacekeeper"),
])
def test_same_card(a, b):
    assert name_key(a) == name_key(b)


def test_different_cards_stay_different():
    names = ["Break", "Break Free", "Elsa - Snow Queen", "Elsa - Ice Maker", "Dragon Fire", "Fire Dragon"]
    assert len({name_key(n) for n in names}) == len(names)


def test_empty():
    assert name_key("") == name_key(None) == ""


def test_strip_promo_suffix():
    assert strip_promo_suffix("Woody - Jungle Guide (Store Championship Participant)") == "Woody - Jungle Guide"
    assert strip_promo_suffix("Dragon Fire") == "Dragon Fire"


@pytest.mark.parametrize("name, parts", [
    ("Lilo & Stitch", ["Lilo", "Stitch"]), ("Chip 'n' Dale", ["Chip", "Dale"]),
    ("Dr. Facilier", ["Dr. Facilier"]), ("Stitch", ["Stitch"]),
])
def test_split_compound_name(name, parts):
    assert split_compound_name(name) == parts
