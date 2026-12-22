"""One Discord message per scan, with one embed per trip."""

from typing import Any

import requests

from .deals import Alert
from .google import search_url
from .http import post

COLOR_NEW = 0x64E6E8
COLOR_CHEAPER = 0x57F287


def send(
    session: requests.Session, webhook: str, origin: str, destination: str, alerts: list[Alert]
) -> None:
    embeds = [_embed(origin, destination, alert) for alert in alerts]
    post(session, webhook, lambda response: None, json={"embeds": embeds})


def _embed(origin: str, destination: str, alert: Alert) -> dict[str, Any]:
    trip = alert.trip
    fields = [
        _field("Depart", f"{trip.depart:%a %d %b %Y}"),
        _field("Return", f"{trip.back:%a %d %b %Y}"),
        _field("Nights", str(trip.nights)),
    ]
    color = COLOR_NEW
    if alert.previous is not None:
        change = trip.price - alert.previous
        fields += [
            _field("Was", f"€{alert.previous}"),
            _field("Change", f"{'+' if change > 0 else '−'}€{abs(change)}"),
        ]
        color = COLOR_CHEAPER if change < 0 else COLOR_NEW
    return {
        "title": f"{origin} → {destination} for €{trip.price}",
        "url": search_url(origin, destination, trip),
        "color": color,
        "fields": fields,
    }


def _field(name: str, value: str) -> dict[str, Any]:
    return {"name": name, "value": value, "inline": True}
