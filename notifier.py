from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import requests


@dataclass(frozen=True)
class DiscordMessage:
    content: str


class DiscordNotifier:
    def __init__(self, webhook_url: Optional[str] = None, timeout_s: int = 15, config_path: str = "config.json") -> None:
        """
        Best practices:
        - In GitHub Actions, store the webhook in a secret and expose it as DISCORD_WEBHOOK_URL.
        - Locally, you can keep discord_webhook_url in config.json.
        """
        resolved = (webhook_url or "").strip()
        if not resolved:
            resolved = (os.getenv("DISCORD_WEBHOOK_URL") or "").strip()
        if not resolved:
            resolved = _load_webhook_from_config(config_path)

        self.webhook_url = (resolved or "").strip()
        self.timeout_s = timeout_s

    def enabled(self) -> bool:
        return bool(self.webhook_url) and "PASTE_YOUR_DISCORD_WEBHOOK_URL_HERE" not in self.webhook_url

    def send(self, message: DiscordMessage) -> bool:
        if not self.enabled():
            if not self.webhook_url:
                print("WARNING: Discord webhook not configured. Set DISCORD_WEBHOOK_URL or config.json:discord_webhook_url.")
            return False

        payload: dict[str, Any] = {"content": message.content}
        try:
            resp = requests.post(
                self.webhook_url,
                data=json.dumps(payload),
                headers={"Content-Type": "application/json"},
                timeout=self.timeout_s,
            )
            if 200 <= resp.status_code < 300:
                return True
            return False
        except requests.RequestException:
            return False


def _load_webhook_from_config(config_path: str) -> str:
    try:
        p = Path(config_path)
        if not p.is_absolute():
            p = Path(__file__).resolve().parent / p
        data = json.loads(p.read_text(encoding="utf-8"))
        return str(data.get("discord_webhook_url", "")).strip()
    except Exception:
        return ""


def format_price_drop(property_name: str, old: int, new: int, url: Optional[str] = None) -> DiscordMessage:
    lines = [
        "🔥 PRICE DROP",
        f"Property: {property_name}",
        f"Old: ${old}",
        f"New: ${new}",
    ]
    if url:
        lines.append(f"Link: {url}")
    return DiscordMessage("\n".join(lines))


def format_price_change(property_name: str, old: int, new: int, url: Optional[str] = None) -> DiscordMessage:
    arrow = "⬇️" if new < old else "⬆️"
    lines = [
        f"{arrow} PRICE CHANGE",
        f"Property: {property_name}",
        f"Old: ${old}",
        f"New: ${new}",
    ]
    if url:
        lines.append(f"Link: {url}")
    return DiscordMessage("\n".join(lines))


def format_new_special(property_name: str, promo_text: str, url: Optional[str] = None) -> DiscordMessage:
    clean = " ".join((promo_text or "").split()).strip()
    if len(clean) > 350:
        clean = clean[:347] + "..."
    lines = [
        "💸 NEW SPECIAL",
        f"Property: {property_name}",
        f"\"{clean}\"",
    ]
    if url:
        lines.append(f"Link: {url}")
    return DiscordMessage("\n".join(lines))


def format_error(property_name: str, message: str, url: Optional[str] = None) -> DiscordMessage:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "⚠️ SCRAPE ERROR",
        f"Property: {property_name}",
        f"Time: {ts}",
        f"Message: {message}",
    ]
    if url:
        lines.append(f"Link: {url}")
    return DiscordMessage("\n".join(lines))

