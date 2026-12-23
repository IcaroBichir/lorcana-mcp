"""Reading owned counts from a collection file."""
import pytest

from lorcana_mcp.collection import load_owned_counts, read_quantity


@pytest.mark.parametrize("text,expected", [
    ("4", 4), ("4.0", 4), (" 2 ", 2), ("", 0), ("0", 0), ("1,000", 1000), ("1,000.0", 1000),
    ("two", None), ("-3", None), ("1.5", None), ("nan", None), ("inf", None), ("1e400", None), ("1,0", None),
])
def test_read_quantity(text, expected):
    assert read_quantity({"Add to Quantity": text}) == expected


def test_missing_quantity_column():
    assert read_quantity({}) == 0
    assert read_quantity({"Add to Quantity": None}) == 0


def test_unreadable_quantity_does_not_stop_the_file(tmp_path):
    f = tmp_path / "c.csv"
    f.write_text("Set Name,Product Name,Add to Quantity\n"
                 "Fabled,Goofy - Musketeer,inf\n"
                 'Fabled,Goofy - Musketeer,"1,000"\n', encoding="utf-8")
    assert list(load_owned_counts(str(f)).values()) == [1000]
