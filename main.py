import argparse
import json
import sys
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from typing import Iterable


@dataclass(frozen=True)
class NewsItem:
    title: str
    link: str = ""
    published: str = ""


def _strip_text(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.split())


def _fetch_url(url: str, timeout_s: float = 15.0) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            # RSS servers sometimes reject requests without a user agent.
            "User-Agent": "news-aggregator/0.1 (+https://example.com)",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return resp.read()


def _parse_rss_or_atom(xml_bytes: bytes) -> list[NewsItem]:
    root = ET.fromstring(xml_bytes)

    # RSS: <channel><item>...</item></channel>
    items: list[NewsItem] = []
    for item in root.findall(".//item"):
        title = _strip_text(item.findtext("title"))
        link = _strip_text(item.findtext("link"))
        published = _strip_text(item.findtext("pubDate"))
        if title:
            items.append(NewsItem(title=title, link=link, published=published))

    # Atom: <entry>...</entry>
    if not items:
        for entry in root.findall(".//entry"):
            title = _strip_text(entry.findtext("title"))
            link = ""
            # Atom link can be <link href="..."/>
            link_el = entry.find("link")
            if link_el is not None:
                link = _strip_text(link_el.attrib.get("href"))
            published = _strip_text(entry.findtext("updated") or entry.findtext("published"))
            if title:
                items.append(NewsItem(title=title, link=link, published=published))

    return items


DEFAULT_FEEDS: list[str] = [
    # Keep these simple so the script works as a tutorial starter.
    "https://rss.nytimes.com/services/xml/rss/nyt/World.xml",
    "https://feeds.bbci.co.uk/news/rss.xml",
]


def _iter_feed_urls(feeds_arg: str | None) -> Iterable[str]:
    if not feeds_arg:
        yield from DEFAULT_FEEDS
        return

    with open(feeds_arg, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            yield line


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Minimal RSS news aggregator (tutorial starter).")
    parser.add_argument(
        "--feeds",
        help="Path to a text file containing RSS/Atom feed URLs (one per line).",
        default=None,
    )
    parser.add_argument("--keyword", help="Filter items where title contains this keyword.", default=None)
    parser.add_argument("--limit", help="Max number of items to print.", type=int, default=10)
    parser.add_argument("--json", action="store_true", help="Output results as JSON.")
    args = parser.parse_args(argv)

    keyword = (args.keyword or "").strip().lower()

    results: list[NewsItem] = []
    for url in _iter_feed_urls(args.feeds):
        try:
            xml_bytes = _fetch_url(url)
            items = _parse_rss_or_atom(xml_bytes)
            for it in items:
                if keyword and keyword not in it.title.lower():
                    continue
                results.append(it)
        except Exception as e:
            # Don't crash the whole script if one feed fails.
            print(f"Warning: failed to fetch/parse feed: {url} ({e})", file=sys.stderr)

    # No sorting by date (different feeds format dates differently). Keep it simple for tutorial use.
    results = results[: max(args.limit, 0)]

    if args.json:
        print(json.dumps([asdict(x) for x in results], ensure_ascii=False, indent=2))
        return 0

    for idx, item in enumerate(results, 1):
        print(f"{idx}. {item.title}")
        if item.link:
            print(f"   {item.link}")
        if item.published:
            print(f"   {item.published}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
