---
name: carfinder
description: Search for vehicles for sale across different vendors then combine the results into one ranked list. Use when the user wants to find, search for, or shop for a car/truck/vehicle.
---

Carfinder

Search multiple vehicle sources in parallel and return one combined, de-duplicated list of matching listings.

1. Gather search criteria

At minimum get:

Make and/or model (at least one is required for AutoTrader.ca / Galaxy Motors; free-text query for Facebook Marketplace)
Year range (min/max), if any
Budget (min/max price), if any
Location (city/town) and search radius, for Facebook Marketplace only

If the user gives a vague request ("find me a cheap SUV"), turn it into concrete criteria before searching — ask a clarifying question if make/model/budget/location are all missing.

2. Run the searches in parallel
For AutoTrader.ca use latitude / longitude as location. Do not use postal code because it is broken for AutoTrader.ca. To get latitude / longitude from a place name the Nominatim API (curl "https://nominatim.openstreetmap.org/search?q=Colwood,BC,Canada&format=json&limit=1") may be blocked by the sandbox network allowlist; if the curl fails use well-known approximate coordinates for the city and tell the user you did so.
Always pass both year_min and year_max to the motor-mcp search tools. Passing year_min alone returns zero results (a known tool quirk). If the user gives only a minimum year, set year_max to the current model year plus one (e.g. 2027 in 2026); if only a maximum, set year_min to 1990.

Call these tools together in one batch (they're independent):

Facebook Marketplace: Use Chrome browser plugin to remote control the browser
AutoTrader.ca: mcp__motor-mcp__search_vehicles_autotraderca with make, model, year_min, year_max. For AutoTrader.ca use latitude / longitude as location. Do not use postal code because it is broken for AutoTrader.ca.
Galaxy Motors: mcp__motor-mcp__search_vehicles_galmo with make, model, year_min, year_max.
SM360 Dealer Network: mcp__motor-mcp__search_vehicles_sm360 with make, model, year_min, year_max. The dealer parameter is required (despite the tool description calling it optional); the call fails without it. There is no "all dealers" option, so make one call per relevant dealer. Valid values: dixieinfiniti (Infiniti, Ontario), groupauto, mbnorthvancouver (Mercedes-Benz, North Vancouver), mbsherbrooke (Mercedes-Benz, Quebec), vidrives (Nanaimo Mitsubishi, Vancouver Island). Call only the dealers that plausibly match the user's region and the make they want (e.g. for Vancouver Island, vidrives and groupauto), and say which dealers were skipped and why.
Harris Auto Group (all Harris locations: Victoria, Duncan, Nanaimo, Parksville, Richmond, Penticton, Kelowna, Grande Prairie): mcp__motor-mcp__search_vehicles_harris with make, model, year_min, year_max, and optional dealer (e.g. "Kia", "Oceanside").
Goxee dealer sites (The Used Car Centre and Williams Auto Sales, both Victoria BC): mcp__motor-mcp__search_vehicles_goxee with make, model, year_min, year_max. The dealer parameter is optional: usedcarcentre or williamsauto (a name substring like "williams" also works); omit it to search both. Make is matched exactly (ignoring case/punctuation), so use full make names ("Chevrolet", not "Chevy"). There is no price filter and results come back cheapest first; inventory is small (~50 cars combined), so one call usually covers it — request page 2 only if total > 25.

Skip a source if the user's criteria don't map to it (e.g. skip Facebook Marketplace if no location was given).
SM360, Harris and Goxee are dealer-specific: call them only when their dealer locations plausibly match the user's region (Goxee only for Victoria / southern Vancouver Island), and say which were skipped and why.

3. Combine and present results
Merge results from all sources called into a single list.
De-duplicate: the same vehicle can appear on several sources (dealers often list on AutoTrader.ca and SM360 as well as their own sites). Match on VIN when available, and keep one row, noting all the sources it appeared on. When a VIN is missing (common at Williams Auto Sales and on Facebook Marketplace), merge only if year, make, model and dealer all match and the odometers are within about 1,000 km; on any weaker match, list both rows.
Filter out anything outside the stated budget or year range that a tool didn't filter natively (Facebook Marketplace's query is free-text and may return loose matches). Goxee has no price filter, so always apply the budget to its results; its model filter is a loose substring match on the listing title, so check each result's model against what the user asked for.
A literal "None" in any motor-mcp result (e.g. "VIN: None") means the field is missing — leave that cell blank.
Filter by the user's region: AutoTrader.ca sorts by proximity but does not exclude far-away listings, so drop results outside the area the user asked for (e.g. mainland BC when they asked for Vancouver Island) using the listing's city.
Sort by Date First Seen descending when the tools provide it. Most tools don't return that field (Galaxy Motors gives "days on lot" only), so otherwise sort by year descending and say so.
Present as a table: Year | Make/Model | Trim | Price | Odometer | Location | Source | Date First Seen (if available) | Link. Facebook Marketplace listings won't have trim/odometer/VIN — leave those blank. Trim is often only in the listing title; leave it blank rather than guessing. Some dealers type free text into the trim field (e.g. Williams: "4 Cyl automatic Sedan"); show it as given or leave it blank, but don't reinterpret it.
Note which sources returned zero results, and which were skipped and why.
Don't fabricate listings or fill in missing fields — leave them blank if the tool didn't return them.
Dig into the listing itself to see if it meets the user's criteria if unclear from the query
