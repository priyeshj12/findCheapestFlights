"""Your own proxies, used in turn. One that fails or gets refused sits out for a while."""

import re
import time
from collections import deque
from pathlib import Path
from threading import Lock
from urllib.parse import quote

from .config import ConfigError

REST_SECONDS = 600.0

URL = re.compile(r"https?://([^\s/@]+@)?[\w.-]+:\d+")
PLAIN = re.compile(r"(?P<host>[\w.-]+):(?P<port>\d+)(:(?P<user>[^\s:]+):(?P<password>\S+))?")


class Proxies:
    def __init__(self, urls: list[str]) -> None:
        self.queue = deque(urls)
        self.resting_until = dict.fromkeys(urls, 0.0)
        self.lock = Lock()

    def __len__(self) -> int:
        return len(self.queue)

    def take(self) -> str:
        """The next proxy that is not resting, or else the one that is rested first."""
        with self.lock:
            now = time.monotonic()
            for _ in range(len(self.queue)):
                proxy = self.queue[0]
                self.queue.rotate(-1)
                if self.resting_until[proxy] <= now:
                    return proxy
            return min(self.queue, key=lambda proxy: self.resting_until[proxy])

    def rest(self, proxy: str) -> None:
        with self.lock:
            self.resting_until[proxy] = time.monotonic() + REST_SECONDS


def load_proxies(path: Path) -> Proxies | None:
    """One proxy per line, None without a file. Errors give the line number, never its text:
    proxies often come with a password."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        raise ConfigError(f"cannot read {path}") from None
    urls = []
    for number, line in enumerate(map(str.strip, lines), 1):
        if not line or line.startswith("#"):
            continue
        if URL.fullmatch(line):
            urls.append(line)
        elif match := PLAIN.fullmatch(line):
            login = ""
            if match["user"]:
                login = f"{quote(match['user'], safe='')}:{quote(match['password'], safe='')}@"
            urls.append(f"http://{login}{match['host']}:{match['port']}")
        else:
            raise ConfigError(
                f"{path}, line {number}: write host:port, host:port:user:password "
                "or http://user:password@host:port"
            )
    return Proxies(list(dict.fromkeys(urls))) if urls else None
