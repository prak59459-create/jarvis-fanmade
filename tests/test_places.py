import pytest

from jarvis import places


@pytest.mark.parametrize(
    ("said", "meant"),
    [
        ("東京都 渋谷区", "東京都 渋谷区"),
        ("東京都渋谷区", "東京都 渋谷区"),
        ("渋谷", "東京都 渋谷区"),
        ("東京", "東京都"),
        ("沖縄", "沖縄県"),
        ("札幌", "北海道 札幌市"),
        # There is a town of that name in the north, too.
        ("横浜", "神奈川県 横浜市"),
        ("横浜市青葉区", "神奈川県 横浜市青葉区"),
        ("府中市", "東京都 府中市"),
        ("どこか", None),
        ("", None),
        (" ", None),
        ("市", None),
    ],
)
def test_a_place_that_somebody_names(said: str, meant: str | None) -> None:
    found = places.find(said)
    assert (found and found.name) == meant


def test_all_of_japan() -> None:
    assert len(places.prefectures()) == 47
    assert len(places.everywhere()) > 1900
    assert all(20 < p.latitude < 46 and 122 < p.longitude < 154 for p in places.everywhere())
    assert places.towns("香川県")[0].name == "香川県"
    # What is written in the settings can be read again.
    assert all(places.find(p.name) == p for p in places.everywhere()[::50])
