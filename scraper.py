from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

from playwright.async_api import Browser, Page, TimeoutError as PlaywrightTimeoutError, async_playwright


PROMO_DEFAULT_KEYWORDS = [
    "special",
    "offer",
    "save",
    "discount",
    "limited time",
    "flash",
    "deal",
    "concession",
    "free",
    "waived",
]


@dataclass
class PropertyConfig:
    name: str
    url: str
    strategy: str
    unit_keywords: list[str]
    selectors_price: list[str]
    selectors_promo: list[str]


@dataclass
class ScrapeResult:
    price: Optional[int] = None
    promo_text: str = ""
    availability: str = ""
    matched_unit_hint: str = ""
    debug: dict[str, Any] | None = None


def normalize_price_to_int(text: str) -> Optional[int]:
    if not text:
        return None
    m = re.search(r"\$\s*([0-9][0-9,]{2,})", text)
    if not m:
        return None
    raw = m.group(1).replace(",", "")
    try:
        return int(raw)
    except ValueError:
        return None


def _contains_any(haystack: str, needles: list[str]) -> bool:
    h = (haystack or "").lower()
    return any(n.lower() in h for n in needles)


async def _safe_inner_text(page: Page, selector: str) -> str:
    try:
        loc = page.locator(selector).first
        if await loc.count() == 0:
            return ""
        txt = await loc.inner_text(timeout=1500)
        return txt or ""
    except Exception:
        return ""


async def _safe_all_text(page: Page) -> str:
    try:
        return await page.inner_text("body", timeout=2500)
    except Exception:
        return ""


async def _dismiss_common_popups(page: Page) -> None:
    candidates = [
        ("button", ["Accept", "I Agree", "Agree", "Got it", "OK", "Okay", "Continue"]),
        ("text", ["Accept", "I Agree", "Agree", "Got it", "OK", "Close", "Dismiss"]),
    ]
    for _ in range(2):
        for kind, texts in candidates:
            for t in texts:
                try:
                    if kind == "button":
                        loc = page.locator(f"button:has-text('{t}')").first
                    else:
                        loc = page.locator(f"text={t}").first
                    if await loc.count() and await loc.is_visible():
                        await loc.click(timeout=1200)
                        await page.wait_for_timeout(300)
                except Exception:
                    continue

        # Escape key often closes modals
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass


async def _try_click_any(page: Page, labels: list[str]) -> bool:
    """
    Best-effort click helper.
    We keep it intentionally broad (text-based) because apartment sites vary a lot.
    """
    for label in labels:
        # Try links and buttons
        for sel in [
            f"a:has-text('{label}')",
            f"button:has-text('{label}')",
            f"[role=button]:has-text('{label}')",
        ]:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=1500)
                    await page.wait_for_timeout(300)
                    await _dismiss_common_popups(page)
                    return True
            except Exception:
                continue
    return False


async def _suggest_selectors(page: Page, unit_keywords: list[str], promo_keywords: list[str]) -> dict[str, list[str]]:
    """
    Returns best-effort CSS selector suggestions for config.json.
    These are NOT guaranteed stable; they are meant to be quick copy/paste starters.
    """
    try:
        suggestions: dict[str, list[str]] = await page.evaluate(
            """
            ({ unitKeywords, promoKeywords }) => {
              const unitKws = (unitKeywords || []).map(s => String(s).toLowerCase());
              const promoKws = (promoKeywords || []).map(s => String(s).toLowerCase());

              function cssEscape(s) {
                // Minimal escape that works for most ids/classes.
                return String(s).replace(/([ !"#$%&'()*+,./:;<=>?@[\\]^`{|}~])/g, "\\\\$1");
              }

              function selectorFor(el) {
                if (!el || el.nodeType !== 1) return "";
                const id = el.getAttribute("id");
                if (id && id.length < 60) return `#${cssEscape(id)}`;

                const testId = el.getAttribute("data-testid") || el.getAttribute("data-test") || el.getAttribute("data-qa");
                if (testId && testId.length < 80) return `[data-testid="${cssEscape(testId)}"]`;

                const aria = el.getAttribute("aria-label");
                if (aria && aria.length < 80) return `[aria-label="${cssEscape(aria)}"]`;

                const tag = el.tagName.toLowerCase();
                const cls = (el.getAttribute("class") || "")
                  .split(/\\s+/)
                  .filter(Boolean)
                  .slice(0, 3)
                  .map(c => `.${cssEscape(c)}`)
                  .join("");
                if (cls) return `${tag}${cls}`;
                return tag;
              }

              function visibleText(el) {
                const t = (el && el.textContent) ? el.textContent : "";
                return t.replace(/\\s+/g, " ").trim();
              }

              function looksLikePrice(t) {
                return /\\$\\s*[0-9][0-9,]{2,}/.test(t);
              }

              const all = Array.from(document.querySelectorAll("body *"));
              const priceCandidates = [];
              const promoCandidates = [];

              for (const el of all) {
                const t = visibleText(el);
                if (!t || t.length < 3) continue;
                if (t.length > 220) continue;

                const low = t.toLowerCase();
                const sel = selectorFor(el);
                if (!sel) continue;

                if (looksLikePrice(t)) {
                  // Prefer elements that mention 4x4/4 bed nearby.
                  const score =
                    (unitKws.some(k => low.includes(k)) ? 5 : 0) +
                    (/(starting at|from|per month|\\/mo|monthly)/i.test(t) ? 2 : 0) +
                    (t.length < 60 ? 1 : 0);
                  priceCandidates.push({ sel, t, score });
                }

                if (promoKws.some(k => low.includes(k))) {
                  const score =
                    (/(special|offer|save|discount|limited time|flash)/i.test(t) ? 3 : 0) +
                    (t.length >= 12 ? 1 : 0);
                  promoCandidates.push({ sel, t, score });
                }
              }

              function top(list) {
                const seen = new Set();
                return list
                  .sort((a, b) => (b.score - a.score) || (a.t.length - b.t.length))
                  .map(x => x.sel)
                  .filter(s => {
                    if (seen.has(s)) return false;
                    seen.add(s);
                    return true;
                  })
                  .slice(0, 5);
              }

              return { price: top(priceCandidates), promo: top(promoCandidates) };
            }
            """,
            {"unitKeywords": unit_keywords, "promoKeywords": promo_keywords},
        )
        if isinstance(suggestions, dict):
            return {
                "price": list(suggestions.get("price") or []),
                "promo": list(suggestions.get("promo") or []),
            }
        return {"price": [], "promo": []}
    except Exception:
        return {"price": [], "promo": []}


def _extract_price_near_unit(text: str, unit_keywords: list[str]) -> tuple[Optional[int], str]:
    if not text:
        return None, ""

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    joined = "\n".join(lines)

    # Try to find a nearby block mentioning 4x4 / 4 bed etc.
    unit_kw_lower = [k.lower() for k in unit_keywords]
    best_price: Optional[int] = None
    best_hint = ""

    for i, ln in enumerate(lines):
        low = ln.lower()
        if any(k in low for k in unit_kw_lower):
            window = "\n".join(lines[i : i + 6])
            price = normalize_price_to_int(window)
            if price is not None:
                best_price = price
                best_hint = ln[:120]
                break

    if best_price is not None:
        return best_price, best_hint

    # Fallback: choose the lowest $ amount on the page (often "starting at")
    prices = [normalize_price_to_int(m.group(0)) for m in re.finditer(r"\$\s*[0-9][0-9,]{2,}", joined)]
    prices = [p for p in prices if isinstance(p, int)]
    if prices:
        return min(prices), "fallback_lowest_price"

    return None, ""


def _extract_promo_text(text: str, promo_keywords: list[str]) -> str:
    if not text:
        return ""

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    hits: list[str] = []
    for ln in lines:
        if _contains_any(ln, promo_keywords):
            if len(ln) >= 12 and not ln.lower().startswith(("privacy", "cookie", "cookies", "terms")):
                hits.append(ln)

    if not hits:
        return ""

    # Pick the "most promo-looking" line (longer tends to be more descriptive)
    hits.sort(key=lambda s: len(s), reverse=True)
    return hits[0]


def _extract_availability(text: str) -> str:
    t = (text or "").lower()
    if "sold out" in t or "fully leased" in t:
        return "sold out"
    if "waitlist" in t:
        return "waitlist"
    if "available now" in t or "available" in t:
        return "available"
    return ""


StrategyFn = Callable[[Page, PropertyConfig, list[str]], "asyncio.Future[ScrapeResult]"]


class ApartmentScraper:
    def __init__(
        self,
        navigation_timeout_ms: int = 30000,
        max_retries_per_site: int = 2,
        promo_keywords: Optional[list[str]] = None,
    ) -> None:
        self.navigation_timeout_ms = navigation_timeout_ms
        self.max_retries_per_site = max_retries_per_site
        self.promo_keywords = promo_keywords or PROMO_DEFAULT_KEYWORDS

        self._strategies: dict[str, StrategyFn] = {
            "park_place_tempe": self._strategy_park_place_tempe,
            "uh_tempe": self._strategy_uh_tempe,
            "canvas_tempe": self._strategy_canvas_tempe,
            "apollo_tempe": self._strategy_apollo_tempe,
            "vertex_tempe": self._strategy_vertex_tempe,
            "nine20_tempe": self._strategy_nine20_tempe,
            "union_tempe": self._strategy_union_tempe,
            "the_carmin": self._strategy_the_carmin,
        }

    async def run(self, prop: PropertyConfig) -> ScrapeResult:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                return await self._run_in_browser(browser, prop)
            finally:
                await browser.close()

    async def _run_in_browser(self, browser: Browser, prop: PropertyConfig) -> ScrapeResult:
        ctx = await browser.new_context()
        page = await ctx.new_page()
        page.set_default_timeout(self.navigation_timeout_ms)
        page.set_default_navigation_timeout(self.navigation_timeout_ms)

        last_err: Optional[str] = None
        for attempt in range(1, self.max_retries_per_site + 1):
            try:
                await page.goto(prop.url, wait_until="domcontentloaded")
                await page.wait_for_load_state("networkidle", timeout=self.navigation_timeout_ms)
                await _dismiss_common_popups(page)
                await page.wait_for_timeout(250)

                strategy = self._strategies.get(prop.strategy, self._strategy_generic)
                result = await strategy(page, prop, self.promo_keywords)
                return result
            except PlaywrightTimeoutError as e:
                last_err = f"Timeout (attempt {attempt}): {e}"
            except Exception as e:
                last_err = f"Error (attempt {attempt}): {e}"

        return ScrapeResult(debug={"error": last_err or "unknown_error"})

    async def _strategy_generic(self, page: Page, prop: PropertyConfig, promo_keywords: list[str]) -> ScrapeResult:
        # 1) Try selectors (if user later fills these in config.json)
        price_texts: list[str] = []
        for sel in prop.selectors_price:
            txt = await _safe_inner_text(page, sel)
            if txt:
                price_texts.append(txt)

        promo_texts: list[str] = []
        for sel in prop.selectors_promo:
            txt = await _safe_inner_text(page, sel)
            if txt:
                promo_texts.append(txt)

        best_price: Optional[int] = None
        hint = ""
        for t in price_texts:
            p = normalize_price_to_int(t)
            if p is not None:
                best_price = p
                hint = "selector_price"
                break

        promo = ""
        if promo_texts:
            promo = max(promo_texts, key=len).strip()

        # 2) Fallback to page text scan
        body_text = await _safe_all_text(page)
        if best_price is None:
            best_price, hint2 = _extract_price_near_unit(body_text, prop.unit_keywords)
            hint = hint or hint2

        if not promo:
            promo = _extract_promo_text(body_text, promo_keywords)

        availability = _extract_availability(body_text)

        debug: dict[str, Any] | None = None
        if best_price is None or not promo:
            sugg = await _suggest_selectors(page, prop.unit_keywords, promo_keywords)
            debug = {"suggested_selectors": sugg}

        return ScrapeResult(
            price=best_price,
            promo_text=promo,
            availability=availability,
            matched_unit_hint=hint,
            debug=debug,
        )

    async def _strategy_park_place_tempe(self, page: Page, prop: PropertyConfig, promo_keywords: list[str]) -> ScrapeResult:
        await _try_click_any(page, ["Floor Plans", "Floorplans", "Pricing", "Availability", "View Floor Plans"])
        return await self._strategy_generic(page, prop, promo_keywords)

    async def _strategy_uh_tempe(self, page: Page, prop: PropertyConfig, promo_keywords: list[str]) -> ScrapeResult:
        await _try_click_any(page, ["Floor Plans", "Pricing", "Apply", "Availability"])
        return await self._strategy_generic(page, prop, promo_keywords)

    async def _strategy_canvas_tempe(self, page: Page, prop: PropertyConfig, promo_keywords: list[str]) -> ScrapeResult:
        await _try_click_any(page, ["Floor Plans", "Pricing", "View Floor Plans", "Now Leasing"])
        return await self._strategy_generic(page, prop, promo_keywords)

    async def _strategy_apollo_tempe(self, page: Page, prop: PropertyConfig, promo_keywords: list[str]) -> ScrapeResult:
        await _try_click_any(page, ["Floor Plans", "Pricing", "Availability"])
        return await self._strategy_generic(page, prop, promo_keywords)

    async def _strategy_vertex_tempe(self, page: Page, prop: PropertyConfig, promo_keywords: list[str]) -> ScrapeResult:
        await _try_click_any(page, ["Floor Plans", "Pricing", "Specials", "Offers", "Availability"])
        return await self._strategy_generic(page, prop, promo_keywords)

    async def _strategy_nine20_tempe(self, page: Page, prop: PropertyConfig, promo_keywords: list[str]) -> ScrapeResult:
        await _try_click_any(page, ["Floor Plans", "Pricing", "Availability", "Specials"])
        return await self._strategy_generic(page, prop, promo_keywords)

    async def _strategy_union_tempe(self, page: Page, prop: PropertyConfig, promo_keywords: list[str]) -> ScrapeResult:
        await _try_click_any(page, ["Floor Plans", "Pricing", "Specials", "Availability"])
        return await self._strategy_generic(page, prop, promo_keywords)

    async def _strategy_the_carmin(self, page: Page, prop: PropertyConfig, promo_keywords: list[str]) -> ScrapeResult:
        await _try_click_any(page, ["Floor Plans", "Pricing", "Availability", "Specials"])
        return await self._strategy_generic(page, prop, promo_keywords)


def property_config_from_dict(d: dict[str, Any]) -> PropertyConfig:
    selectors = d.get("selectors") or {}
    return PropertyConfig(
        name=str(d.get("name", "")).strip(),
        url=str(d.get("url", "")).strip(),
        strategy=str(d.get("strategy", "generic")).strip(),
        unit_keywords=list(d.get("unit_keywords") or []),
        selectors_price=list(selectors.get("price") or []),
        selectors_promo=list(selectors.get("promo") or []),
    )

