import argparse
import logging
import os
import random
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests

from . import __doc__ as flights_doc
from . import discord
from .config import Config, ConfigError, check_webhook, load_config
from .evaluate import Deal
from .google import GoogleFlights
from .http import RequestFailed, Throttled
from .proxies import load_proxies
from .render import details, title, verdict
from .scan import Notify, Scanner
from .store import Stats, Store

log = logging.getLogger("flights")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m flights", description=flights_doc)
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--once", action="store_true", help="scan once and exit, for cron")
    parser.add_argument(
        "--dry-run", action="store_true", help="scan once, print, send and record nothing"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")

    try:
        config = load_config(args.config)
        webhook = None if args.dry_run else check_webhook(os.environ.get("DISCORD_WEBHOOK_URL"))
        proxies = load_proxies(args.config.with_name("proxies.txt"))
    except ConfigError as error:
        log.error("%s", error)
        return 2
    if proxies:
        log.info("Taking turns through %d proxies for Google", len(proxies))

    people = config.travellers
    scope = f"{people.currency}, {people.adults} adults, {people.children} children"
    store = Store(None if args.dry_run else args.config.with_name("prices.db"), scope)
    scanner = Scanner(config, GoogleFlights(config, proxies), store, _notifier(config, webhook))
    once = args.once or args.dry_run
    while date.today() <= config.last_departure:
        failed = False
        try:
            scanner.run(date.today())
        except (RequestFailed, Throttled) as error:
            log.error("Scan stopped: %s", error)
            failed = True
        if once:
            return int(failed)
        # A little randomness, so that restarts do not line up with other clients.
        time.sleep(config.alerts.check_every_minutes * 60 * random.uniform(0.9, 1.1))
    log.info("The travel window is over, nothing left to watch")
    return 0


def _notifier(config: Config, webhook: str | None) -> Notify:
    session = requests.Session()

    def notify(deal: Deal, stats: Stats | None) -> None:
        if webhook:
            discord.send(session, webhook, deal, config, stats)
            log.info("Sent: %s, %d/100", title(deal, config), deal.score.total)
            return
        lines = [title(deal, config), verdict(deal, config)]
        for name, text in details(deal, config, stats):
            lines += [f"[{name}]", *(f"  {line}" for line in text.splitlines())]
        print("\n" + re.sub(r"\*\*", "", "\n".join([*lines, deal.link])))

    return notify


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        # sys.exit would first wait for the workers: up to 45 seconds for an answer from Google, or
        # minutes when they are retrying. Whatever is finished is already in the database.
        sys.stdout.flush()
        os._exit(130)
