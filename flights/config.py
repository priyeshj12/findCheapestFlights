"""Settings from a TOML file, checked before the first request goes out."""

import re
import tomllib
from dataclasses import MISSING, dataclass, fields
from datetime import date, timedelta
from pathlib import Path

AIRPORT = re.compile(r"[A-Z]{3}")
WEBHOOK = re.compile(r"https://(\w+\.)?discord(app)?\.com/api/(v\d+/)?webhooks/\d+/[\w-]+")
MAX_NIGHTS = 180


class ConfigError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Config:
    origin: str
    destination: str
    earliest_departure: date
    latest_return: date
    min_nights: int
    max_nights: int
    alert_below: int
    min_drop: int = 10
    check_every_minutes: int = 60

    @property
    def last_departure(self) -> date:
        return self.latest_return - timedelta(days=self.min_nights)


def load_config(path: Path) -> Config:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error.strerror}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} is not valid TOML: {error}") from None

    known = {field.name: field for field in fields(Config)}
    problems = [f"unknown setting '{name}'" for name in raw.keys() - known.keys()]
    for name, field in known.items():
        if name not in raw:
            if field.default is MISSING:
                problems.append(f"'{name}' is missing")
        elif type(raw[name]) is not field.type:
            hint = " (write it without quotes)" if field.type is not str else ""
            problems.append(f"'{name}' must be of type {field.type.__name__}{hint}")  # type: ignore[union-attr]
    if not problems:
        config = Config(**raw)
        problems = _check(config)
    if problems:
        raise ConfigError(f"{path}: " + "; ".join(sorted(problems)))
    return config


def check_webhook(url: str | None) -> str:
    if not url:
        raise ConfigError("DISCORD_WEBHOOK_URL is not set (use --dry-run to go without Discord)")
    if not WEBHOOK.fullmatch(url):
        raise ConfigError("DISCORD_WEBHOOK_URL is not a Discord webhook URL")
    return url


def _check(config: Config) -> list[str]:
    rules = {
        "'origin' must be a three-letter airport code such as AMS": AIRPORT.fullmatch(
            config.origin
        ),
        "'destination' must be a three-letter airport code such as ICN": AIRPORT.fullmatch(
            config.destination
        ),
        "'origin' and 'destination' are the same": config.origin != config.destination,
        f"nights must satisfy 1 <= min_nights <= max_nights <= {MAX_NIGHTS}": (
            1 <= config.min_nights <= config.max_nights <= MAX_NIGHTS
        ),
        "'min_nights' does not fit between 'earliest_departure' and 'latest_return'": (
            config.earliest_departure <= config.last_departure
        ),
        "'alert_below', 'min_drop' and 'check_every_minutes' must be at least 1": (
            min(config.alert_below, config.min_drop, config.check_every_minutes) >= 1
        ),
    }
    return [problem for problem, passed in rules.items() if not passed]
