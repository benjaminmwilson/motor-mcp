"""Tests for the Harris Auto Group (harris) datasource."""

from urllib.parse import unquote
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from datasources.harris import (
    HarrisBlockedError,
    HarrisExtras,
    PROXY_URL,
    SEARCH_URL,
    build_api_url,
    search_inventory,
)


def _inner_url(full_url: str) -> str:
    """Extract and decode the VMS API URL from the proxy wrapper."""
    after_endpoint = full_url.split("endpoint=", 1)[1]
    encoded = after_endpoint.split("&action=", 1)[0]
    return unquote(encoded)


def test_build_api_url_all_filters():
    url = build_api_url("Jeep", ["Wrangler"], 2018, 2022, ["Harris Kia"])
    inner = _inner_url(url)
    assert "cp=2861" in inner
    assert "mk=Jeep" in inner
    assert "md=Wrangler" in inner
    assert "fn=Harris%20Kia" in inner
    assert "yr=2018,2022" in inner
    assert "pg=1" in inner
    assert "rpp=30" in inner


def test_build_api_url_always_scopes_to_used():
    url = build_api_url(None, None, None, None)
    inner = _inner_url(url)
    assert "sc=used" in inner


def test_build_api_url_make_only():
    url = build_api_url("Honda", None, None, None)
    inner = _inner_url(url)
    assert "mk=Honda" in inner
    assert "md=" not in inner
    assert "fn=" not in inner
    assert "yr=" not in inner


def test_build_api_url_multiple_models_comma_joined():
    url = build_api_url("Jeep", ["Wrangler", "Wrangler 4xe"], None, None)
    inner = _inner_url(url)
    assert "md=Wrangler%2CWrangler%204xe" in inner


def test_build_api_url_year_min_only():
    url = build_api_url(None, None, 2020, None)
    inner = _inner_url(url)
    assert "yr=2020,2020" in inner


def test_build_api_url_year_max_only():
    url = build_api_url(None, None, None, 2019)
    inner = _inner_url(url)
    assert "yr=1900,2019" in inner


def test_build_api_url_special_chars_encoded():
    url = build_api_url("Land Rover", ["Range Rover"], None, None)
    inner = _inner_url(url)
    assert "mk=Land%20Rover" in inner
    assert "md=Range%20Rover" in inner


def test_build_api_url_pagination():
    url = build_api_url("Ford", None, None, None, page=3, per_page=10)
    inner = _inner_url(url)
    assert "pg=3" in inner
    assert "rpp=10" in inner


def test_build_api_url_proxy_wrapper():
    url = build_api_url("Ford", None, None, None)
    assert url.startswith(PROXY_URL + "?endpoint=")
    assert url.endswith("&action=vms_data")


def _vms_vehicle(vehicle_id: int, year: int, make: str = "Jeep", model: str = "Wrangler",
                  price: float = 30000.0, odometer: int = 50000, demo: int = 0,
                  dealer: str = "Harris Victoria Chrysler Dodge Jeep Ram") -> dict:
    return {
        "vehicle_id": vehicle_id,
        "vin": f"VIN{vehicle_id}",
        "stock_number": f"S{vehicle_id}",
        "year": year,
        "make": make,
        "model": model,
        "trim": "Sport",
        "sale_class": "Used",
        "demo": demo,
        "body_style": "SUV",
        "drive_train": "4x4",
        "transmission": "Automatic",
        "fuel_type": "Gas",
        "engine": "3.6L V6",
        "exterior_color": "Black",
        "interior_color": "Grey",
        "odometer": odometer,
        "internet_price": price,
        "asking_price": price,
        "msrp": price + 2000,
        "days_on_lot": 10,
        "vdp_url": f"https://www.harrisvictoriachryslerdodgejeepram.ca/vehicles/{year}/{make}/{model}/id{vehicle_id}",
        "company_data": {"company_name": dealer, "company_city": "Victoria", "company_province": "BC"},
    }


def _mock_response(total_vehicles: int, vehicles: list, md=None, fn=None):
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status = MagicMock()
    summary = {"total_vehicles": total_vehicles}
    if md is not None:
        summary["md"] = [{"name": n, "amount": 1} for n in md]
    if fn is not None:
        summary["fn"] = [{"name": n, "amount": 1} for n in fn]
    resp.json.return_value = {"summary": summary, "results": vehicles}
    return resp


def _blocked_response():
    resp = MagicMock()
    resp.status_code = 429
    resp.raise_for_status = MagicMock()
    resp.json.side_effect = ValueError("not JSON")
    return resp


def _noop_response():
    """Response for a warm-up GET to SEARCH_URL, whose body is never read."""
    resp = MagicMock()
    resp.raise_for_status = MagicMock()
    return resp


def _mock_session(*api_responses):
    """A session whose first GET (the SEARCH_URL warm-up) is a no-op and
    whose following GETs return api_responses in order."""
    mock_session = AsyncMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)
    mock_session.get = AsyncMock(side_effect=[_noop_response(), *api_responses])
    return mock_session


@pytest.fixture(autouse=True)
def no_delay():
    with patch("datasources.harris.asyncio.sleep", new=AsyncMock()) as sleep:
        yield sleep


@pytest.mark.asyncio
async def test_search_inventory_basic_result():
    vehicles = [_vms_vehicle(1, 2020), _vms_vehicle(2, 2019, dealer="Harris Kia")]
    mock_session = _mock_session(_mock_response(2, vehicles))

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        result = await search_inventory(None, None, None, None)

    assert result["total"] == 2
    v = result["vehicles"][0]
    assert v["year"] == 2020
    assert v["make"] == "Jeep"
    assert v["model"] == "Wrangler"
    assert v["condition"] == "Used"
    assert v["dealer"] == "Harris Victoria Chrysler Dodge Jeep Ram"
    assert v["city"] == "Victoria"
    assert v["province"] == "BC"
    assert v["vin"] == "VIN1"
    assert v["url"] == "https://www.harrisvictoriachryslerdodgejeepram.ca/vehicles/2020/Jeep/Wrangler/id1"
    assert result["vehicles"][1]["dealer"] == "Harris Kia"


@pytest.mark.asyncio
async def test_search_inventory_demo_flag_sets_condition():
    vehicles = [_vms_vehicle(1, 2020, demo=1), _vms_vehicle(2, 2019, demo=0)]
    mock_session = _mock_session(_mock_response(2, vehicles))

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        result = await search_inventory(None, None, None, None)

    assert result["vehicles"][0]["condition"] == "Demo"
    assert result["vehicles"][1]["condition"] == "Used"


@pytest.mark.asyncio
async def test_search_inventory_no_filters_makes_single_api_call(no_delay):
    mock_session = _mock_session(_mock_response(196, [_vms_vehicle(1, 2020)]))

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        result = await search_inventory("Jeep", None, None, None)

    assert result["total"] == 196
    assert mock_session.get.call_count == 2
    no_delay.assert_not_called()


@pytest.mark.asyncio
async def test_search_inventory_model_resolved_to_exact_names_server_side(no_delay):
    """The VMS API's "md" filter needs exact model names, so the model text is
    matched against the facet list and every containing name is sent."""
    facets = _mock_response(149, [], md=["Wrangler", "Wrangler 4xe", "Cherokee", "Grand Cherokee"])
    data = _mock_response(2, [_vms_vehicle(1, 2020), _vms_vehicle(2, 2021, model="Wrangler 4xe")])
    mock_session = _mock_session(facets, data)

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        result = await search_inventory("Jeep", "wrangler", None, None)

    assert result["total"] == 2
    facet_inner = _inner_url(mock_session.get.call_args_list[1].args[0])
    assert "md=" not in facet_inner
    assert "rpp=1&" in facet_inner
    data_inner = _inner_url(mock_session.get.call_args_list[2].args[0])
    assert "md=Wrangler%2CWrangler%204xe" in data_inner
    delay = no_delay.call_args.args[0]
    assert 2.0 <= delay <= 3.0


@pytest.mark.asyncio
async def test_search_inventory_unknown_model_returns_empty_without_data_call():
    facets = _mock_response(149, [], md=["Wrangler", "Cherokee"])
    mock_session = _mock_session(facets)

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        result = await search_inventory("Jeep", "Mustang", None, None)

    assert result["total"] == 0
    assert result["vehicles"] == []
    assert mock_session.get.call_count == 2


@pytest.mark.asyncio
async def test_search_inventory_dealer_filter_resolved_from_facets():
    facets = _mock_response(1669, [], fn=["Harris Kia", "Harris Mazda", "Harris Oceanside GM"])
    data = _mock_response(1, [_vms_vehicle(1, 2020, dealer="Harris Kia")])
    mock_session = _mock_session(facets, data)

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        result = await search_inventory(None, None, None, None, extras=HarrisExtras(dealer="kia"))

    assert result["vehicles"][0]["dealer"] == "Harris Kia"
    data_inner = _inner_url(mock_session.get.call_args_list[2].args[0])
    assert "fn=Harris%20Kia" in data_inner
    assert "Mazda" not in data_inner


@pytest.mark.asyncio
async def test_search_inventory_spans_api_pages_when_per_page_exceeds_cap(no_delay):
    page1 = _mock_response(45, [_vms_vehicle(i, 2020) for i in range(30)])
    page2 = _mock_response(45, [_vms_vehicle(i, 2020) for i in range(30, 45)])
    mock_session = _mock_session(page1, page2)

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        result = await search_inventory(None, None, None, None, per_page=50)

    assert result["total"] == 45
    assert [v["vin"] for v in result["vehicles"]] == [f"VIN{i}" for i in range(45)]
    assert "pg=2" in _inner_url(mock_session.get.call_args_list[2].args[0])
    assert no_delay.call_count == 1


@pytest.mark.asyncio
async def test_search_inventory_page_offset_maps_onto_api_pages():
    # page=2, per_page=25 -> vehicles 25..49 -> API pages 1 (25..29) and 2 (30..49)
    page1 = _mock_response(100, [_vms_vehicle(i, 2020) for i in range(30)])
    page2 = _mock_response(100, [_vms_vehicle(i, 2020) for i in range(30, 60)])
    mock_session = _mock_session(page1, page2)

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        result = await search_inventory(None, None, None, None, page=2, per_page=25)

    assert [v["vin"] for v in result["vehicles"]] == [f"VIN{i}" for i in range(25, 50)]


@pytest.mark.asyncio
async def test_search_inventory_retries_once_after_block():
    mock_session = _mock_session(_blocked_response(), _noop_response(), _mock_response(1, [_vms_vehicle(1, 2020)]))

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        result = await search_inventory(None, None, None, None)

    assert result["total"] == 1
    assert mock_session.get.call_args_list[2].args[0] == SEARCH_URL


@pytest.mark.asyncio
async def test_search_inventory_raises_when_still_blocked():
    mock_session = _mock_session(_blocked_response(), _noop_response(), _blocked_response())

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        with pytest.raises(HarrisBlockedError):
            await search_inventory(None, None, None, None)


@pytest.mark.asyncio
async def test_search_inventory_visits_search_url_before_api_call():
    mock_session = _mock_session(_mock_response(0, []))

    with patch("datasources.harris.AsyncSession", return_value=mock_session):
        await search_inventory(None, None, None, None)

    first_call = mock_session.get.call_args_list[0]
    assert first_call.args[0] == SEARCH_URL
