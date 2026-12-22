"""Goxee datasource — server-rendered inventory on Goxee Dealer websites.

Goxee (goxeedealer.com) hosts websites for small independent dealers. Sites
are Goxee-powered if their footer reads "Copyright © Goxee Dealer", or if
they load scripts from static.goxeedealer.com and images from
goxee.s3.amazonaws.com.

There is no JSON API: the inventory page is rendered server-side, and
`/?showall=true` lists every vehicle on one page. The site's own filters take
numeric make/model IDs, so instead we fetch the whole (small) inventory and
filter locally. The listing cards only carry make, title, year, rounded km and
price, so each vehicle on the requested page is enriched from its detail page
(VDP), whose spec table holds VIN, stock, trim, drivetrain, colour etc.
"""

import asyncio
import html as htmllib
import re
from dataclasses import dataclass, field
from typing import Optional

from curl_cffi.requests import AsyncSession


@dataclass(frozen=True)
class Dealer:
    name: str
    base_url: str
    city: str
    province: str


REGISTRY: dict[str, Dealer] = {
    "usedcarcentre": Dealer(
        name="The Used Car Centre",
        base_url="https://www.usedcarcentre.ca",
        city="Victoria",
        province="BC",
    ),
    "williamsauto": Dealer(
        name="Williams Auto Sales",
        base_url="https://www.williamsauto.ca",
        city="Victoria",
        province="BC",
    ),
}


@dataclass
class GoxeeExtras:
    dealer: Optional[str] = field(
        default=None,
        metadata={
            "description": (
                "Limit results to dealers whose key or name contains this text "
                f"(case-insensitive). Known dealers: {', '.join(REGISTRY)}. "
                "Omit to search all dealers."
            ),
        },
    )


LISTING_PATH = "/?showall=true"

_CARD_RE = re.compile(r'<a href="(/vehicle/(\d+)/[^"]*)">\s*<div class="gp-item">(.*?)</a>', re.S)
_TITLE_RE = re.compile(r'<div class="gp-item-info">\s*<b>(.*?)</b>(.*?)<div class="gp-item-info-bottom">', re.S)
_YEAR_RE = re.compile(r'<div class="gp-item-info-year">\s*(\d{4})')
_PRICE_RE = re.compile(r'<span class="gt-now-price">\s*\$([\d,]+)')
_ATTR_RE = re.compile(
    r'<td class="gp-veh-attr-key">(.*?)</td>\s*<td class="gp-veh-attr-value">(.*?)</td>\s*</tr>', re.S,
)


def _text(fragment: str) -> str:
    return " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _int(s: Optional[str]) -> Optional[int]:
    digits = re.sub(r"\D", "", s or "")
    return int(digits) if digits else None


def _norm(s: str) -> str:
    # "Mercedes-Benz" == "mercedes benz", "F-150" == "F150"
    return re.sub(r"[^a-z0-9]", "", s.lower())


def select_dealers(needle: Optional[str]) -> list[tuple[str, Dealer]]:
    if not needle:
        return list(REGISTRY.items())
    n = needle.lower()
    return [(k, d) for k, d in REGISTRY.items() if n in k or n in d.name.lower()]


def parse_listing(page_html: str, dealer: Dealer) -> list[dict]:
    """Parse the vehicle cards on a Goxee `/?showall=true` page."""
    vehicles = []
    seen = set()
    for path, vid, card in _CARD_RE.findall(page_html):
        if vid in seen:
            continue
        seen.add(vid)
        title = _TITLE_RE.search(card)
        year = _YEAR_RE.search(card)
        price = _PRICE_RE.search(card)
        vehicles.append({
            "id": vid,
            "url": dealer.base_url + path,
            "make": _text(title.group(1)) if title else None,
            "title": _text(title.group(2)) if title else "",
            "year": int(year.group(1)) if year else None,
            "price_cad": _int(price.group(1)) if price else None,
        })
    return vehicles


def parse_vdp(page_html: str) -> dict[str, str]:
    """Return the VDP spec table as {label: value}, e.g. {"VIN": "1G1...", "Exterior Color": "Blue"}."""
    attrs = {}
    for key, value in _ATTR_RE.findall(page_html):
        # The table is rendered twice (desktop + mobile); keep the first.
        attrs.setdefault(_text(key), _text(value))
    return attrs


def matches(v: dict, make: Optional[str], model: Optional[str],
            year_min: Optional[int], year_max: Optional[int]) -> bool:
    if make and _norm(v.get("make") or "") != _norm(make):
        return False
    # Card titles are "Model Trim ..." free text, so match the model as a substring.
    if model and _norm(model) not in _norm(v.get("title") or ""):
        return False
    year = v.get("year")
    if year_min and (year is None or year < year_min):
        return False
    if year_max and (year is None or year > year_max):
        return False
    return True


def to_vehicle(card: dict, attrs: dict[str, str], dealer: Dealer) -> dict:
    return {
        "year": _int(attrs.get("Year")) or card["year"],
        "make": attrs.get("Make") or card["make"],
        "model": attrs.get("Model") or card["title"],
        "trim": attrs.get("Trim"),
        "condition": attrs.get("Condition") or "Used",
        "body_style": attrs.get("Body Style"),
        "drivetrain": attrs.get("Drive"),
        "transmission": attrs.get("Transmission"),
        "fuel_type": attrs.get("Fuel"),
        "engine": attrs.get("Engine"),
        "exterior_colour": attrs.get("Exterior Color"),
        "interior_colour": attrs.get("Interior Color"),
        "odometer_km": _int(attrs.get("Kilometers")),
        "price_cad": card["price_cad"],
        "stock": attrs.get("Stock #"),
        "vin": attrs.get("VIN"),
        "dealer": dealer.name,
        "city": dealer.city,
        "province": dealer.province,
        "url": card["url"],
    }


async def search_inventory(
    make: Optional[str],
    model: Optional[str],
    year_min: Optional[int],
    year_max: Optional[int],
    page: int = 1,
    per_page: int = 25,
    extras: GoxeeExtras = GoxeeExtras(),
) -> dict:
    dealers = select_dealers(extras.dealer)
    if not dealers:
        return {"total": 0, "page": page, "per_page": per_page, "vehicles": []}

    async with AsyncSession(impersonate="chrome131") as client:
        async def fetch(url: str) -> str:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.text

        listings = await asyncio.gather(*(fetch(d.base_url + LISTING_PATH) for _, d in dealers))
        cards = [
            (card, dealer)
            for (_, dealer), listing in zip(dealers, listings)
            for card in parse_listing(listing, dealer)
            if matches(card, make, model, year_min, year_max)
        ]
        cards.sort(key=lambda cd: (cd[0]["price_cad"] is None, cd[0]["price_cad"] or 0))

        offset = (page - 1) * per_page
        page_cards = cards[offset:offset + per_page]
        vdps = await asyncio.gather(*(fetch(card["url"]) for card, _ in page_cards))

    vehicles = [
        to_vehicle(card, parse_vdp(vdp), dealer)
        for (card, dealer), vdp in zip(page_cards, vdps)
    ]
    return {"total": len(cards), "page": page, "per_page": per_page, "vehicles": vehicles}
