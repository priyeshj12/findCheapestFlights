import argparse
import logging
import os
import sys
import time
from datetime import date
from pathlib import Path

import requests

from . import __doc__ as flights_doc
from . import discord
from .config import Config, ConfigError, check_webhook, load_config
from .deals import pick_alerts
from .google import GoogleFlights
from .http import RequestFailed
from .store import Store

log = logging.getLogger("flights")


def scan(
    config: Config,
    google: GoogleFlights,
    store: Store,
    session: requests.Session,
    webhook: str | None,
) -> None:
    """Search, notify, and only then remember.

    If Discord is down nothing is saved, so the next scan sees the same news and tries again.
    """
    trips = google.search(config, date.today())
    last_seen = store.last_seen()
    alerts = pick_alerts(trips, last_seen, store.alerted(), config.alert_below, config.min_drop)
    cheapest = min((trip.price for trip in trips), default=None)
    log.info("%d trips, cheapest €%s, %d worth an alert", len(trips), cheapest, len(alerts))
    for alert in alerts:
        trip = alert.trip
        was = f" (was €{alert.previous})" if alert.previous is not None else ""
        log.info("€%d%s  %s to %s, %d nights", trip.price, was, *trip.dates, trip.nights)

    if webhook is None:
        return
    if alerts:
        discord.send(session, webhook, config.origin, config.destination, alerts)
    store.save(trips, last_seen, alerts, forget_from=config.alert_below + config.min_drop)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m flights", description=flights_doc)
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--once", action="store_true", help="scan once and exit, for cron")
    parser.add_argument(
        "--dry-run", action="store_true", help="only print, without sending or recording anything"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")

    try:
        config = load_config(args.config)
        webhook = None if args.dry_run else check_webhook(os.environ.get("DISCORD_WEBHOOK_URL"))
    except ConfigError as error:
        log.error("%s", error)
        return 2

    google = GoogleFlights()
    session = requests.Session()
    store = Store(args.config.with_name("prices.db"), f"{config.origin}-{config.destination}")
    while date.today() <= config.last_departure:
        try:
            scan(config, google, store, session, webhook)
        except RequestFailed as error:
            log.error("Scan failed: %s", error)
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(config.check_every_minutes * 60)
    log.info("The travel window is over, nothing left to watch")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
