"""Check that the source URL of every shipped rule still answers.

Not part of `skillchecker lint`, which never uses the network: a scheduled workflow runs it.
It collects each http(s) URL in the `source` of every rule skillchecker ships (host profiles,
rule packs, and the findings it reports itself), and requests each once: HEAD, then GET when
HEAD gets no 2xx answer, following redirects, with retries and a pause between two requests to
one host. A URL is

- live: a 2xx answer;
- unverified: 401, 403 or 429, which a bot wall or a rate limit gives, so the page may exist;
- dead: any other answer, such as 404, 410 or a redirect that does not end, or no answer
  after the retries.

URLs not tried before the run's deadline are reported as unchecked. It prints each URL that is
not live, and exits 1 when one is dead.

Usage: python scripts/check_sources.py [--pause S] [--retries N] [--timeout S] [--deadline S]
"""
import argparse
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urlunsplit

UNVERIFIED_STATUSES = frozenset({401, 403, 429})
USER_AGENT = "skillchecker-source-check (+https://github.com/yaooqinn/skillchecker)"
# A URL ends at a space, a quote, a bracket or backtick; a ';' or other punctuation that ends a
# citation is trimmed off its end (see _trimmed).
URL = re.compile(r"https?://[^\s<>\"'`\[\]{}]+", re.IGNORECASE)


def shipped_sources() -> list[str]:
    """The `source` of every rule skillchecker ships: those of the host profiles and rule
    packs, and those of the findings the engine and the baseline report themselves."""
    from skillchecker import baseline, engine
    from skillchecker.config import PACKS, load_pack, load_profiles
    from skillchecker.model import Rule

    sources = [rule.source for profile in load_profiles([]).values()
               for kind in profile.kinds.values() for rule in kind.rules]
    sources += [raw["source"] for path in sorted(PACKS.glob("*.yaml"))
                for raw in load_pack(path.stem)]
    sources += [value.source for module in (engine, baseline) for value in vars(module).values()
                if isinstance(value, Rule)]
    return sources


def _trimmed(url: str) -> str:
    """`url` without the punctuation of the text around it: a trailing '.', ',', ':' or ';',
    and a trailing ')' that opens nowhere in the URL, as in '(see https://a.test/x)'."""
    while True:
        if url[-1] in ".,:;":
            url = url[:-1]
        elif url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        else:
            return url


def urls_in(sources: Iterable[str]) -> list[str]:
    """Each distinct URL the sources cite, without its fragment, in the order first cited. A
    scheme with no host after it, as in 'url must use https://', cites nothing."""
    found: dict[str, None] = {}
    for source in sources:
        for match in URL.finditer(source):
            parts = urlsplit(_trimmed(match.group()))
            if parts.hostname:
                found[urlunsplit(parts._replace(fragment=""))] = None
    return list(found)


def status_of(url: str, timeout: float) -> int | None:
    """The status of the last request: HEAD, then GET when HEAD gets no 2xx answer, after
    redirects; None when GET gets no answer. A redirect that does not end gives its 3xx."""
    status = None
    for method in ("HEAD", "GET"):
        request = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
        except (urllib.error.URLError, OSError, ValueError):
            status = None
    return status


def verdict(status: int | None) -> str:
    if status is not None and 200 <= status < 300:
        return "live"
    return "unverified" if status in UNVERIFIED_STATUSES else "dead"


def check(urls: list[str], pause: float, retries: int, timeout: float, deadline: float,
          fetch: Callable[[str, float], int | None] = status_of
          ) -> dict[str, tuple[str, int | None]]:
    """(verdict, last status) of each URL, or ("unchecked", None) for one not tried within
    `deadline` seconds. The URLs of one host are requested one after another, `pause` seconds
    apart; a URL that is not live is tried again up to `retries` times, with a longer pause
    each time."""
    end = time.monotonic() + deadline
    by_host: dict[str, list[str]] = defaultdict(list)
    for url in urls:
        by_host[urlsplit(url).hostname or ""].append(url)
    results: dict[str, tuple[str, int | None]] = {}
    lock = threading.Lock()

    def one_host(host_urls: list[str]) -> None:
        for i, url in enumerate(host_urls):
            result: tuple[str, int | None] = ("unchecked", None)
            for attempt in range(retries + 1):
                wait = pause * (attempt + 1) if i or attempt else 0
                if time.monotonic() + wait >= end:
                    break
                time.sleep(wait)
                status = fetch(url, timeout)
                result = (verdict(status), status)
                if result[0] == "live":
                    break
            with lock:
                results[url] = result

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(one_host, by_host.values()))
    return results


def _seconds(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value >= 0):
        raise argparse.ArgumentTypeError(f"{text} is not a number of seconds")
    return value


def _count(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"{text} is negative")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pause", type=_seconds, default=1.0,
                        help="seconds between two requests to one host (default 1)")
    parser.add_argument("--retries", type=_count, default=2,
                        help="more tries for a URL that is not live (default 2)")
    parser.add_argument("--timeout", type=_seconds, default=20.0,
                        help="seconds to wait for each answer (default 20)")
    parser.add_argument("--deadline", type=_seconds, default=1200.0,
                        help="seconds after which no URL is tried (default 1200)")
    args = parser.parse_args(argv)
    urls = urls_in(shipped_sources())
    results = check(urls, args.pause, args.retries, args.timeout, args.deadline)
    counts: dict[str, int] = defaultdict(int)
    for url in urls:
        kind, status = results[url]
        counts[kind] += 1
        if kind != "live":
            print(f"{kind}: {url}" if kind == "unchecked"
                  else f"{kind}: {url} ({'no answer' if status is None else status})")
    print(f"{len(urls)} source URLs: {counts['live']} live, {counts['unverified']} unverified "
          f"(401, 403 or 429), {counts['unchecked']} unchecked, {counts['dead']} dead")
    return 1 if counts["dead"] else 0


if __name__ == "__main__":
    sys.exit("fails on purpose, to test the scheduled-issue job (this branch is never merged)")
    sys.exit(main())
