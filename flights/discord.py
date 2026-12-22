"""One Discord message per deal."""

import requests

from .config import Config
from .evaluate import Deal
from .http import post
from .render import details, footer, title, verdict
from .store import Stats

COLORS = {
    "Exceptional": 0xF1C40F,
    "Excellent": 0x57F287,
    "Good": 0x64E6E8,
    "Average": 0x95A5A6,
    "Poor": 0xE67E22,
}
MAX_FIELD = 1024


def send(
    session: requests.Session, webhook: str, deal: Deal, config: Config, stats: Stats | None
) -> None:
    embed = {
        "title": title(deal, config),
        "url": deal.link,
        "description": verdict(deal, config),
        "color": COLORS[deal.score.label],
        "fields": [
            {"name": name, "value": text[:MAX_FIELD]} for name, text in details(deal, config, stats)
        ],
        "footer": {"text": footer()},
    }
    post(session, webhook, lambda response: None, json={"embeds": [embed]})
