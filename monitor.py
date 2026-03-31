from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from notifier import (
    DiscordNotifier,
    format_new_special,
    format_price_change,
    format_price_drop,
)
from scraper import ApartmentScraper, ScrapeResult, property_config_from_dict


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
STATE_PATH = ROOT / "state.json"


@dataclass
class PropertyState:
    price: Optional[int] = None
    promo_text: str = ""
    availability: str = ""


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except json.JSONDecodeError:
        return default


def _save_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _clean_promo(s: str) -> str:
    return " ".join((s or "").split()).strip()


def _should_alert_new_promo(old: str, new: str) -> bool:
    old_c = _clean_promo(old)
    new_c = _clean_promo(new)
    if not new_c:
        return False
    if not old_c:
        return True
    if new_c == old_c:
        return False
    # If the new promo includes the old promo, it's usually the same thing with extra text.
    if old_c and old_c in new_c:
        return False
    return True


async def _scrape_one(
    scraper: ApartmentScraper,
    prop_dict: dict[str, Any],
) -> tuple[str, dict[str, Any], ScrapeResult]:
    prop = property_config_from_dict(prop_dict)
    result = await scraper.run(prop)
    return prop.name, prop_dict, result


async def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    logging.info("Starting apartment monitor run")

    config = _load_json(CONFIG_PATH, default={})
    if not config or "properties" not in config:
        logging.error("Missing or invalid config.json. Create/repair %s", CONFIG_PATH)
        return 2

    promo_keywords = list(config.get("promo_keywords") or [])
    nav_timeout_ms = int(config.get("navigation_timeout_ms") or 30000)
    retries = int(config.get("max_retries_per_site") or 2)

    notifier = DiscordNotifier(config_path=str(CONFIG_PATH))
    scraper = ApartmentScraper(
        navigation_timeout_ms=nav_timeout_ms,
        max_retries_per_site=retries,
        promo_keywords=promo_keywords,
    )

    state = _load_json(STATE_PATH, default={"version": 1, "properties": {}})
    state_props: dict[str, Any] = state.get("properties") or {}

    properties: list[dict[str, Any]] = list(config.get("properties") or [])
    if not properties:
        logging.error("No properties listed in config.json.")
        return 2

    for prop_dict in properties:
        name = str(prop_dict.get("name", "")).strip() or "Unknown"
        url = str(prop_dict.get("url", "")).strip()

        try:
            logging.info("Scraping: %s", name)
            prop_name, _, res = await _scrape_one(scraper, prop_dict)

            prev_raw = state_props.get(prop_name) or {}
            prev = PropertyState(
                price=prev_raw.get("price"),
                promo_text=str(prev_raw.get("promo_text") or ""),
                availability=str(prev_raw.get("availability") or ""),
            )

            # Save current (even if missing some fields) so we keep learning over time.
            state_props[prop_name] = {
                "price": res.price,
                "promo_text": _clean_promo(res.promo_text),
                "availability": res.availability,
                "last_unit_hint": res.matched_unit_hint,
                "last_url": url,
            }

            # Alert logic (avoid spam)
            if isinstance(prev.price, int) and isinstance(res.price, int):
                if res.price < prev.price:
                    notifier.send(format_price_drop(prop_name, prev.price, res.price, url=url))
                    logging.info("Alerted price drop: %s (%s -> %s)", prop_name, prev.price, res.price)
                else:
                    if res.price != prev.price:
                        notifier.send(format_price_change(prop_name, prev.price, res.price, url=url))
                        logging.info("Alerted price change: %s (%s -> %s)", prop_name, prev.price, res.price)
            elif prev.price is None and isinstance(res.price, int):
                logging.info("First observed price for %s: %s", prop_name, res.price)

            if _should_alert_new_promo(prev.promo_text, res.promo_text):
                notifier.send(format_new_special(prop_name, res.promo_text, url=url))
                logging.info("Alerted new promo for %s", prop_name)

            # Helpful hint: suggest selectors when extraction is weak
            if res.debug and isinstance(res.debug, dict):
                sugg = res.debug.get("suggested_selectors")
                if isinstance(sugg, dict):
                    price_s = sugg.get("price") or []
                    promo_s = sugg.get("promo") or []
                    if (res.price is None and price_s) or (not _clean_promo(res.promo_text) and promo_s):
                        logging.info("Selector suggestions for %s (paste into config.json):", prop_name)
                        if res.price is None and price_s:
                            logging.info("  selectors.price: %s", price_s)
                        if not _clean_promo(res.promo_text) and promo_s:
                            logging.info("  selectors.promo: %s", promo_s)

        except Exception as e:
            # Never crash the whole run due to one website.
            logging.exception("Failed scraping %s: %s", name, e)
            # We intentionally do not alert Discord on scrape errors to avoid spam.
            continue

    state["properties"] = state_props
    _save_json(STATE_PATH, state)
    logging.info("Done. State saved to %s", STATE_PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

