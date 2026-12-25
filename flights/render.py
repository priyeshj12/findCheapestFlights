"""One deal in words, for the console and for Discord."""

from datetime import datetime

from .airlines import ON_TIME_PERCENT
from .config import Config
from .evaluate import Deal, warnings
from .models import CABINS, Leg
from .store import Stats

SYMBOLS = {"EUR": "€", "GBP": "£", "USD": "$"}


def money(amount: int, currency: str) -> str:
    symbol = SYMBOLS.get(currency, f"{currency} ")
    return f"{'−' if amount < 0 else ''}{symbol}{abs(amount):,}"


def title(deal: Deal, config: Config) -> str:
    price = money(deal.offer.price, config.travellers.currency)
    route = deal.trip.route.replace("-", " → ")
    return f"{route}, {price}, {deal.trip.cabin}"


def verdict(deal: Deal, config: Config) -> str:
    """Why this is worth a message."""
    currency = config.travellers.currency
    reasons = [f"**{deal.score.label} deal, {deal.score.total}/100.**"]
    if usual := deal.offer.usual:
        if deal.discount > 0:
            text = f"{money(deal.discount, currency)} below the usual"
        elif deal.discount < 0:
            text = f"{money(-deal.discount, currency)} above the usual"
        else:
            text = "Right at the usual"
        reasons.append(f"{text} {money(usual.usual, currency)}.")
    if deal.previous is not None:
        change = deal.trip.price - deal.previous
        word = "down" if change < 0 else "up"
        reasons.append(f"The lowest price is {word} {money(abs(change), currency)}.")
    if deal.trend:
        reasons.append(f"{deal.trend.advice}.")
    return " ".join(reasons)


def details(deal: Deal, config: Config, stats: Stats | None) -> list[tuple[str, str]]:
    """Everything known about the deal, as (heading, text)."""
    return [
        *((_leg_name(deal, index), _leg(leg)) for index, leg in enumerate(deal.offer.legs)),
        ("Price", _price(deal, config)),
        ("Luggage", _luggage(deal, config)),
        *([("Check before booking", "\n".join(found))] if (found := _warnings(deal)) else []),
        ("Score", _score(deal)),
        ("Price history", _history(deal, config, stats)),
        *([("Other classes, same dates", _classes(deal, config))] if deal.others else []),
        *([("Cheaper nearby", _nearby(deal, config))] if deal.nearby else []),
        ("On time in 2025 (Cirium)", _punctuality(deal)),
    ]


def footer() -> str:
    return (
        f"Checked {datetime.now():%d %b %Y %H:%M}. Google does not report refund and change "
        "rules, baggage weights or terminals."
    )


def _leg_name(deal: Deal, index: int) -> str:
    leg = deal.offer.legs[index]
    stops = {0: "direct", 1: "1 stop"}.get(leg.stops, f"{leg.stops} stops")
    ends = f"{leg.flights[0].origin} → {leg.flights[-1].destination}"
    return f"{ends}, {_duration(leg.minutes)}, {stops}"


def _leg(leg: Leg) -> str:
    lines = [f"{_moment(leg.departs)} to {_moment(leg.arrives)}"]
    waits = [*leg.connections, None]
    for flight, wait in zip(leg.flights, waits, strict=True):
        extras = [
            f"operated by {flight.operated_by}" if flight.operated_by else "",
            flight.aircraft or "",
            f"legroom {flight.legroom}" if flight.legroom else "",
        ]
        facts = ", ".join(extra for extra in extras if extra)
        lines.append(
            f"**{flight.code} {flight.number}** {flight.airline}, "
            f"{flight.origin} {flight.departs:%H:%M} → {flight.destination} {flight.arrives:%H:%M}"
            f" ({_duration(flight.minutes)}{f'; {facts}' if facts else ''})"
        )
        if wait:
            lines.append(f"⤷ {_duration(wait.minutes)} in {wait.arrive_at}")
    return "\n".join(lines)


def _price(deal: Deal, config: Config) -> str:
    people = config.travellers
    cost = deal.cost
    offer = deal.offer
    each = money(round(cost.ticket / people.count), people.currency)
    split = f" for {people.count} travellers, {each} each" if people.count > 1 else ""
    lines = [f"Ticket {money(cost.ticket, people.currency)}{split}, taxes included"]
    lines.append(f"Sold by {offer.seller}")
    if offer.airline_price is not None and not offer.airline_direct:
        lines.append(f"{money(offer.airline_price, people.currency)} from the airline itself")
    if cost.ground:
        lines.append(
            f"+ {money(cost.ground, people.currency)} getting to and from the airport "
            f"(your figure, {_duration(deal.trip.ground_minutes)} each way)"
        )
    if cost.missing_bags is None:
        lines.append("+ checked luggage: not clear if it is included")
    elif cost.bag_fees is None:
        lines.append(f"+ {cost.missing_bags} checked bag(s) at an unknown fee")
    elif cost.bag_fees:
        lines.append(f"+ {money(cost.bag_fees, people.currency)} checked luggage (your estimate)")
    if cost.total != cost.ticket or not cost.complete:
        lines.append(
            f"**Total {money(cost.total, people.currency)}"
            f"{'' if cost.complete else ' plus luggage'}**"
        )
    return "\n".join(lines)


def _luggage(deal: Deal, config: Config) -> str:
    def pieces(amount: int | None) -> str:
        return "unknown" if amount is None else f"{amount} included" if amount else "not included"

    bags = deal.offer.bags
    together = " (for everyone together)" if config.travellers.count > 1 else ""
    return f"Cabin bag: {pieces(bags.carry_on)}\nChecked: {pieces(bags.checked)}{together}"


def _warnings(deal: Deal) -> list[str]:
    return [f"⚠️ {warning}" for warning in warnings(deal.trip, deal.offer)]


def _score(deal: Deal) -> str:
    parts = " · ".join(f"{p.name} {p.points:.0f}/{p.out_of}" for p in deal.score.parts)
    unknown = deal.score.unknown
    lines = [parts, f"The flight itself, price aside: {deal.score.comfort}/100"]
    if unknown:
        lines.append(f"Not counted, because unknown: {', '.join(unknown)}")
    return "\n".join(lines)


def _history(deal: Deal, config: Config, stats: Stats | None) -> str:
    currency = config.travellers.currency
    lines = []
    if usual := deal.offer.usual:
        low, high = money(usual.low, currency), money(usual.high, currency)
        lines.append(f"Usually {low} to {high} ({usual.source})")
    if trend := deal.trend:
        move = trend.direction + (
            "" if trend.direction == "steady" else f" ({trend.percent:+.0f}% in 30 days)"
        )
        lines.append(
            f"Price is {move}, now lower than on {trend.cheaper_than}% of the last "
            f"{trend.days} days. A trend, not a promise."
        )
    else:
        lines.append("Not enough history yet to say where the price is going.")
    if stats and stats.checks > 1:
        lines.append(
            f"This route since {stats.since:%d %b}: {money(stats.lowest, currency)} to "
            f"{money(stats.highest, currency)}, median {money(stats.median, currency)}, "
            f"average {money(stats.average, currency)}"
        )
    return "\n".join(lines)


def _classes(deal: Deal, config: Config) -> str:
    lines = []
    for other in deal.others:
        name = f"{other.cabin.capitalize()} from {money(other.price, config.travellers.currency)}"
        extra = round(100 * deal.trip.price / other.price) - 100
        lines.append(
            f"{name} ({other.percent:+d}%)"
            if CABINS.index(other.cabin) > CABINS.index(deal.trip.cabin)
            else f"{name} (this one costs {extra}% more)"
        )
    return "\n".join(lines)


def _nearby(deal: Deal, config: Config) -> str:
    assert deal.nearby
    saving = money(deal.trip.cost - deal.nearby.cost, config.travellers.currency)
    days = " to ".join(f"{stretch.day:%a %d %b}" for stretch in deal.nearby.stretches)
    return f"{days} saves {saving}"


def _punctuality(deal: Deal) -> str:
    airlines = {flight.code: flight.airline for flight in deal.offer.flights}
    return ", ".join(
        f"{name} {ON_TIME_PERCENT[code]:.0f}%"
        if code in ON_TIME_PERCENT
        else f"{name}: no figure published"
        for code, name in airlines.items()
    )


def _moment(moment: datetime) -> str:
    offset = moment.utcoffset()
    hours = offset.total_seconds() / 3600 if offset is not None else 0
    return f"{moment:%a %d %b %H:%M} (UTC{hours:+g})"


def _duration(minutes: int) -> str:
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"
