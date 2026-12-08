"""Harris Auto Group (harris) datasource — Convertus VMS API via WordPress proxy.

Same Convertus VMS backend as Galaxy Motors (datasources/galmo.py). The group
site (harrisauto.ca) has a single inventory ID that pools the used stock of
every Harris location (Victoria CDJR, Harris Kia, Harris Oceanside GM, Duncan
Dodge, Richmond Hyundai, Penticton, Kelowna, Grande Prairie, ...), and each
vehicle carries its own dealer in company_data.

The site sits behind Cloudflare, which answers bursts of requests with a 429
"Just a moment..." HTML page, and the API caps rpp at 30 regardless of what is
asked for. So we keep requests few (filters are resolved server-side) and space
out the follow-up calls within one search with a random 2-3s delay.
"""

import asyncio
import random
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import quote

from curl_cffi.requests import AsyncSession


@dataclass
class HarrisExtras:
    dealer: Optional[str] = field(
        default=None,
        metadata={
            "description": (
                "Limit results to Harris locations whose name contains this text "
                "(case-insensitive), e.g. 'Victoria', 'Kia', 'Oceanside', 'Duncan'. "
                "Omit to search all locations."
            ),
        },
    )


INVENTORY_ID = "2861"
SEARCH_URL = "https://www.harrisauto.ca/vehicles/used/"
PROXY_URL = "https://www.harrisauto.ca/wp-content/plugins/convertus-vms/include/php/ajax-vehicles.php"
VMS_API_BASE = "https://vms.prod.convertus.rocks/api/filtering/"

# The API silently returns at most this many vehicles per page.
API_MAX_PER_PAGE = 30
DELAY_MS_RANGE = (2000, 3000)

API_HEADERS = {
    "Referer": SEARCH_URL,
    "Accept": "application/json, text/javascript, */*; q=0.01",
}


class HarrisBlockedError(RuntimeError):
    pass


def build_api_url(
    make: Optional[str],
    models: Optional[list[str]],
    year_min: Optional[int],
    year_max: Optional[int],
    dealers: Optional[list[str]] = None,
    page: int = 1,
    per_page: int = API_MAX_PER_PAGE,
) -> str:
    # Build the VMS API endpoint that the WP PHP proxy will forward to.
    # sc=used restricts to used inventory, matching the site's /vehicles/used/
    # page. md and fn take exact names, comma-separated for multiple values.
    params = [f"cp={INVENTORY_ID}", "ln=en", "sc=used"]
    if make:
        params.append(f"mk={quote(make, safe='')}")
    if models:
        params.append(f"md={quote(','.join(models), safe='')}")
    if dealers:
        params.append(f"fn={quote(','.join(dealers), safe='')}")
    if year_min and year_max:
        params.append(f"yr={year_min},{year_max}")
    elif year_min:
        params.append(f"yr={year_min},{year_min}")
    elif year_max:
        params.append(f"yr=1900,{year_max}")
    params.extend([f"pg={page}", f"rpp={per_page}", "st=price,asc"])

    endpoint = VMS_API_BASE + "?" + "&".join(params)
    return f"{PROXY_URL}?endpoint={quote(endpoint)}&action=vms_data"


def _matching_names(facet: list[dict], needle: str) -> list[str]:
    needle = needle.lower()
    return [f["name"] for f in facet if needle in (f.get("name") or "").lower()]


async def _delay():
    await asyncio.sleep(random.randint(*DELAY_MS_RANGE) / 1000)


async def _get_json(client: AsyncSession, url: str) -> dict:
    # Cloudflare blocks come back as a 429 or an HTML challenge page rather than
    # JSON. Re-visit the SRP to refresh cookies and retry once before giving up.
    for attempt in range(2):
        resp = await client.get(url, headers=API_HEADERS)
        if resp.status_code != 429:
            resp.raise_for_status()
            try:
                return resp.json()
            except ValueError:
                pass
        if attempt == 0:
            await _delay()
            await client.get(SEARCH_URL)
            await _delay()
    raise HarrisBlockedError("harrisauto.ca is rate limiting requests (Cloudflare); try again shortly")


async def search_inventory(
    make: Optional[str],
    model: Optional[str],
    year_min: Optional[int],
    year_max: Optional[int],
    page: int = 1,
    per_page: int = 25,
    extras: HarrisExtras = HarrisExtras(),
) -> dict:
    empty = {"total": 0, "page": page, "per_page": per_page, "vehicles": []}

    async with AsyncSession(impersonate="chrome131") as client:
        # Visit SRP first to pick up session cookies before the AJAX calls
        await client.get(SEARCH_URL)

        # The VMS API's md/fn filters need exact names, so resolve the user's
        # model/dealer text against the facets of a 1-vehicle query, then filter
        # server-side with every name that contains it (e.g. "Wrangler" ->
        # "Wrangler,Wrangler 4xe,Wrangler JK").
        models = dealers = None
        if model or extras.dealer:
            facets = await _get_json(client, build_api_url(make, None, year_min, year_max, per_page=1))
            summary = facets.get("summary", {})
            if model:
                models = _matching_names(summary.get("md", []), model)
                if not models:
                    return empty
            if extras.dealer:
                dealers = _matching_names(summary.get("fn", []), extras.dealer)
                if not dealers:
                    return empty
            await _delay()

        # Map the caller's page/per_page onto the API's fixed 30-per-page pages.
        offset = (page - 1) * per_page
        first_api_page = offset // API_MAX_PER_PAGE + 1
        last_api_page = (offset + per_page - 1) // API_MAX_PER_PAGE + 1

        results = []
        total = 0
        for api_page in range(first_api_page, last_api_page + 1):
            if api_page > first_api_page:
                await _delay()
            data = await _get_json(client, build_api_url(
                make, models, year_min, year_max, dealers, api_page, API_MAX_PER_PAGE,
            ))
            total = data.get("summary", {}).get("total_vehicles", 0)
            page_results = data.get("results", [])
            results.extend(page_results)
            if len(page_results) < API_MAX_PER_PAGE:
                break

    start = offset - (first_api_page - 1) * API_MAX_PER_PAGE
    results = results[start:start + per_page]

    vehicles = []
    for v in results:
        company = v.get("company_data") or {}
        vehicles.append({
            "year": v.get("year"),
            "make": v.get("make"),
            "model": v.get("model"),
            "trim": v.get("trim"),
            "condition": "Demo" if v.get("demo") else (v.get("sale_class") or "Used"),
            "body_style": v.get("body_style"),
            "drivetrain": v.get("drive_train"),
            "transmission": v.get("transmission"),
            "fuel_type": v.get("fuel_type"),
            "engine": v.get("engine"),
            "exterior_colour": v.get("exterior_color"),
            "interior_colour": v.get("interior_color"),
            "odometer_km": v.get("odometer"),
            "price_cad": v.get("internet_price") or v.get("asking_price"),
            "msrp_cad": v.get("msrp"),
            "stock": v.get("stock_number"),
            "vin": v.get("vin"),
            "days_on_lot": v.get("days_on_lot"),
            "dealer": company.get("company_name"),
            "city": company.get("company_city"),
            "province": company.get("company_province"),
            "url": v.get("vdp_url"),
        })

    return {"total": total, "page": page, "per_page": per_page, "vehicles": vehicles}
