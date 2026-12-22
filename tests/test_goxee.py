"""Tests for the Goxee dealer-site datasource."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from datasources.goxee import (
    REGISTRY,
    GoxeeExtras,
    matches,
    parse_listing,
    parse_vdp,
    search_inventory,
    select_dealers,
)

UCC = REGISTRY["usedcarcentre"]
WIL = REGISTRY["williamsauto"]


def _card(vid: str, slug: str, make: str, title: str, year: int, km: str, now: str, org: str = "") -> str:
    org_html = f'<span class="gt-org-price">{org}</span>' if org else ""
    return (
        f'<div class="gp-search-items gt-flsc-m"><a href="/vehicle/{vid}/{slug}/"><div class="gp-item">'
        '<div class="gp-item-container-rel"><div class="gp-item-container-abs">'
        f'<div class="gp-item-qbuts"><div class="gp-veh-shortbut-heart-small" vehid="{vid}"><div></div></div></div>'
        f'<div class="gp-item-info-ml"></div><div class="gp-item-info"><b>{make}</b> {title}'
        f'<div class="gp-item-info-bottom"><div class="gp-item-info-year">{year}</div>'
        f'<div class="gp-item-info-miles">{km} kilometers</div>'
        f'<div class="gp-item-info-price">{org_html}<span class="gt-now-price">{now}</span></div>'
        '</div></div></div></div></div></a>'
        # Some themes repeat the link (e.g. "?cf=true" compare button) after the card.
        f'<a href="/forms.php?cid={vid}&t=2">Ask</a></div>'
    )


LISTING = "".join([
    _card("1108786", "2011-FORD-EXPLORER-LIMITED", "Ford", "Explorer Limited", 2011, "195k", "$10,990"),
    _card("1087352", "2014-ACURA-RDX-AWD-TECH-PKG", "Acura", "RDX AWD TECH PKG REDUCED Tech Pkg Tbelt done",
          2014, "225k", "$15,585", org="$17,585"),
    _card("1104000", "2014-FORD-F-150-XLT", "Ford", "F-150 XLT", 2014, "211k", "$14,995"),
    _card("1105000", "2010-MERCEDES-BENZ-ML-350", "Mercedes-Benz", "ML 350 BlueTEC", 2010, "245k", "$9,888"),
])

VDP_ROWS = (
    '<tr><td class="gp-veh-attr-key">VIN</td><td class="gp-veh-attr-value">1G1BC5SMXJ7246908</td></tr>'
    '<tr><td class="gp-veh-attr-key">Stock #</td><td class="gp-veh-attr-value">E4721</td></tr>'
    '<tr><td class="gp-veh-attr-key">Year</td><td class="gp-veh-attr-value">2018</td></tr>'
    '<tr><td class="gp-veh-attr-key">Make</td><td class="gp-veh-attr-value">Chevrolet</td></tr>'
    '<tr><td class="gp-veh-attr-key">Model</td><td class="gp-veh-attr-value">Cruze</td></tr>'
    '<tr><td class="gp-veh-attr-key">Trim</td><td class="gp-veh-attr-value">LS</td></tr>'
    '<tr><td class="gp-veh-attr-key">Kilometers</td><td class="gp-veh-attr-value">60,589</td></tr>'
    '<tr><td class="gp-veh-attr-key">Drive</td><td class="gp-veh-attr-value">FWD: Front Wheel Drive</td></tr>'
    '<tr><td class="gp-veh-attr-key">Exterior Color</td><td class="gp-veh-attr-value">'
    '<table cellspacing="0" cellpadding="0"><tr><td><div class="gp-veh-color" style="background:#0000FF;"></div>'
    '</td><td>Blue</td></tr></table></td></tr>'
    '<tr><td class="gp-veh-attr-key">Condition</td><td class="gp-veh-attr-value">Used</td></tr>'
)
VDP = f'<table style="width:100%;">{VDP_ROWS}</table><table>{VDP_ROWS.replace("E4721", "DUPLICATE")}</table>'


# ---------------------------------------------------------------------------
# parse_listing / parse_vdp
# ---------------------------------------------------------------------------

def test_parse_listing_fields():
    cards = parse_listing(LISTING, UCC)
    assert len(cards) == 4
    first = cards[0]
    assert first["id"] == "1108786"
    assert first["url"] == "https://www.usedcarcentre.ca/vehicle/1108786/2011-FORD-EXPLORER-LIMITED/"
    assert first["make"] == "Ford"
    assert first["title"] == "Explorer Limited"
    assert first["year"] == 2011
    assert first["price_cad"] == 10990


def test_parse_listing_discounted_price_uses_now_price():
    acura = parse_listing(LISTING, WIL)[1]
    assert acura["price_cad"] == 15585
    assert acura["url"].startswith("https://www.williamsauto.ca/vehicle/1087352/")


def test_parse_listing_empty():
    assert parse_listing("<html>No vehicles</html>", UCC) == []


def test_parse_vdp_nested_colour_and_first_table_wins():
    attrs = parse_vdp(VDP)
    assert attrs["VIN"] == "1G1BC5SMXJ7246908"
    assert attrs["Stock #"] == "E4721"
    assert attrs["Exterior Color"] == "Blue"
    assert attrs["Kilometers"] == "60,589"
    assert attrs["Drive"] == "FWD: Front Wheel Drive"


# ---------------------------------------------------------------------------
# matches / select_dealers
# ---------------------------------------------------------------------------

def test_matches_make_ignores_case_and_punctuation():
    cards = parse_listing(LISTING, UCC)
    assert [c["id"] for c in cards if matches(c, "mercedes benz", None, None, None)] == ["1105000"]
    assert [c["id"] for c in cards if matches(c, "FORD", None, None, None)] == ["1108786", "1104000"]


def test_matches_model_substring():
    cards = parse_listing(LISTING, UCC)
    assert [c["id"] for c in cards if matches(c, None, "F150", None, None)] == ["1104000"]
    assert [c["id"] for c in cards if matches(c, "Acura", "rdx", None, None)] == ["1087352"]


def test_matches_year_range():
    cards = parse_listing(LISTING, UCC)
    assert [c["id"] for c in cards if matches(c, None, None, 2012, None)] == ["1087352", "1104000"]
    assert [c["id"] for c in cards if matches(c, None, None, None, 2010)] == ["1105000"]


def test_select_dealers():
    assert len(select_dealers(None)) == len(REGISTRY)
    assert [k for k, _ in select_dealers("williams")] == ["williamsauto"]
    assert [k for k, _ in select_dealers("Used Car")] == ["usedcarcentre"]
    assert select_dealers("nope") == []


# ---------------------------------------------------------------------------
# search_inventory
# ---------------------------------------------------------------------------

def _mock_session(pages: dict[str, str]):
    async def get(url):
        resp = MagicMock()
        resp.text = pages.get(url, VDP if "/vehicle/" in url else "")
        resp.raise_for_status = MagicMock()
        return resp

    client = MagicMock()
    client.get = AsyncMock(side_effect=get)
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=client)
    session.__aexit__ = AsyncMock(return_value=False)
    return session, client


@pytest.mark.asyncio
async def test_search_inventory_filters_sorts_and_enriches():
    session, client = _mock_session({"https://www.usedcarcentre.ca/?showall=true": LISTING})
    with patch("datasources.goxee.AsyncSession", return_value=session):
        result = await search_inventory("Ford", None, None, None, extras=GoxeeExtras(dealer="usedcarcentre"))

    assert result["total"] == 2
    prices = [v["price_cad"] for v in result["vehicles"]]
    assert prices == [10990, 14995]
    v = result["vehicles"][0]
    assert v["vin"] == "1G1BC5SMXJ7246908"
    assert v["odometer_km"] == 60589
    assert v["exterior_colour"] == "Blue"
    assert v["dealer"] == "The Used Car Centre"
    assert v["url"].endswith("/vehicle/1108786/2011-FORD-EXPLORER-LIMITED/")
    # 1 listing + 2 VDPs
    assert client.get.call_count == 3


@pytest.mark.asyncio
async def test_search_inventory_all_dealers_and_pagination():
    session, client = _mock_session({
        "https://www.usedcarcentre.ca/?showall=true": LISTING,
        "https://www.williamsauto.ca/?showall=true": LISTING,
    })
    with patch("datasources.goxee.AsyncSession", return_value=session):
        result = await search_inventory(None, None, 2000, None, page=2, per_page=3)

    assert result["total"] == 8
    assert len(result["vehicles"]) == 3
    # Only the listings and the 3 VDPs on the requested page are fetched.
    assert client.get.call_count == 2 + 3


@pytest.mark.asyncio
async def test_search_inventory_unknown_dealer_makes_no_requests():
    with patch("datasources.goxee.AsyncSession") as session_cls:
        result = await search_inventory("Ford", None, None, None, extras=GoxeeExtras(dealer="nope"))
    assert result["total"] == 0
    session_cls.assert_not_called()
