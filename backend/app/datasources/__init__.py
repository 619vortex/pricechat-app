"""The unified data-source and licensing layer (owner, 2026-12-17: "easily connect APIs, test them, inspect their data and make them available
to the investigator"). Consolidates what existed, adds no new engine:

    registry.py  ONE source registry: the code registries (growth.sources, the News Desk feeds + FEED_LICENCE, the primary collectors)
                 seeded into the data_sources table, plus sources added in Admin
    licence.py   ONE licence gate: allowed(source, use) for use in internal | detect | publish | investigate (strictest wins)
    health.py    per-source health, recorded by growth.primary.Fetch on every request (success, error, latency, 429)
    spec.py      the declarative REST/JSON/CSV collector for simple APIs
    tools.py     the investigator's tools (list_tools / call_tool), generated from the registry: docs/intel/TOOLS_CONTRACT.md

Nothing in this package publishes anything.
"""
