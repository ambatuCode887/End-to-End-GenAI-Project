"""
YouTube ingestion via public RSS feeds (no API key required).

RSS URL format:
  https://www.youtube.com/feeds/videos.xml?channel_id=CHANNEL_ID

CHANNEL_ID is a 24-character id starting with "UC" (e.g. UCX6OQ3DkcsbYNE6H8uQQuVA).
@handles do NOT work in the RSS URL — resolve them to a channel id first.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from youtube_transcript_api import (
    YouTubeTranscriptApi,
    TranscriptsDisabled,
    NoTranscriptFound,
)

import feedparser
import requests

CHANNEL_ID_RE = re.compile(r"UC[\w-]{22}")
FEED_URL_TEMPLATE = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "youtube_channels.json"

USER_AGENT = "ai-news-aggregator/0.1 (+https://github.com/ambatuCode887/End-to-End-GenAI-Project)"


@dataclass(frozen=True)
class YouTubeVideo:
    channel_id: str
    video_id: str
    title: str
    url: str
    published_at: datetime
    channel_name: str | None = None


def build_feed_url(channel_id: str) -> str:
    normalized = resolve_channel_id(channel_id)
    return FEED_URL_TEMPLATE.format(channel_id=normalized)


def resolve_channel_id(channel: str) -> str:
    """
    Accept:
      - UC... channel id (24 chars, starts with UC)
      - https://www.youtube.com/channel/UC...
      - https://www.youtube.com/@handle
      - @handle
    """
    raw = channel.strip()
    if not raw:
        raise ValueError("Channel identifier cannot be empty")

    if re.fullmatch(r"UC[\w-]{22}", raw):
        return raw

    if "/channel/" in raw:
        match = CHANNEL_ID_RE.search(raw)
        if match:
            return match.group(0)

    handle = _extract_handle(raw)
    if handle:
        return _resolve_handle_to_channel_id(handle)

    raise ValueError(
        f"Could not resolve channel id from: {channel!r}. "
        "Use a UC... id or a youtube.com/@handle / channel/UC... URL."
    )


def _extract_handle(value: str) -> str | None:
    value = value.strip()
    if value.startswith("@"):
        return value[1:]
    match = re.search(r"youtube\.com/@([\w.-]+)", value)
    if match:
        return match.group(1)
    return None


def _resolve_handle_to_channel_id(handle: str) -> str:
    url = f"https://www.youtube.com/@{handle}"
    html = _fetch_text(url)
    # Common patterns in YouTube page HTML
    for pattern in (
        r'"channelId":"(UC[\w-]{22})"',
        r'"externalId":"(UC[\w-]{22})"',
        r"channel_id=(UC[\w-]{22})",
        r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"',
    ):
        match = re.search(pattern, html)
        if match:
            return match.group(1)
    raise ValueError(f"Could not find channel id for @{handle}")


def _fetch_text(url: str, timeout_s: float = 20.0) -> str:
    resp = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=timeout_s,
    )
    resp.raise_for_status()
    return resp.text


def _parse_published(entry: dict[str, Any]) -> datetime | None:
    if entry.get("published_parsed"):
        return datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
    published = entry.get("published") or entry.get("updated")
    if not published:
        return None
    try:
        dt = parsedate_to_datetime(published)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _video_id_from_entry(entry: dict[str, Any]) -> str:
    link = entry.get("link") or ""
    match = re.search(r"v=([\w-]{11})", link) or re.search(r"/shorts/([\w-]{11})", link)
    if match:
        return match.group(1)
    entry_id = entry.get("id", "")
    match = re.search(r"video:([\w-]{11})", entry_id) or re.search(
        r"([\w-]{11})$", entry_id
    )
    if match:
        return match.group(1)
    return entry_id or "unknown"


def fetch_recent_videos(
    channel: str,
    *,
    hours: float = 24.0,
    channel_name: str | None = None,
    now: datetime | None = None,
) -> list[YouTubeVideo]:
    channel_id = resolve_channel_id(channel)
    feed_url = build_feed_url(channel_id)
    parsed = feedparser.parse(
        feed_url,
        agent=USER_AGENT,
    )
    if getattr(parsed, "bozo", False) and not parsed.entries:
        raise RuntimeError(f"Failed to parse feed for {channel_id}: {parsed.bozo_exception}")

    cutoff = (now or datetime.now(timezone.utc)) - timedelta(hours=hours)
    videos: list[YouTubeVideo] = []

    for entry in parsed.entries:
        published_at = _parse_published(entry)
        if published_at is None:
            continue
        if published_at < cutoff:
            continue

        title = (entry.get("title") or "").strip()
        url = entry.get("link") or ""
        videos.append(
            YouTubeVideo(
                channel_id=channel_id,
                video_id=_video_id_from_entry(entry),
                title=title,
                url=url,
                published_at=published_at,
                channel_name=channel_name,
            )
        )

    videos.sort(key=lambda v: v.published_at, reverse=True)
    return videos


def load_channel_ids_from_config(path: Path | str = DEFAULT_CONFIG) -> list[dict[str, str]]:
    config_path = Path(path)
    data = json.loads(config_path.read_text(encoding="utf-8"))
    channels = data.get("channels", [])
    if not isinstance(channels, list):
        raise ValueError(f"Invalid config: expected 'channels' list in {config_path}")
    return channels


def fetch_recent_videos_for_channels(
    channels: list[dict[str, str]],
    *,
    hours: float = 24.0,
) -> dict[str, list[YouTubeVideo]]:
    results: dict[str, list[YouTubeVideo]] = {}
    for ch in channels:
        name = ch.get("name") or ch.get("channel_id") or ch.get("handle", "unknown")
        identifier = ch.get("channel_id") or ch.get("handle") or ch.get("url")
        if not identifier:
            print(f"Skipping channel with no id/handle: {ch}", file=sys.stderr)
            continue
        try:
            videos = fetch_recent_videos(
                identifier,
                hours=hours,
                channel_name=name,
            )
            results[name] = videos
        except Exception as exc:
            print(f"Warning: failed for {name}: {exc}", file=sys.stderr)
            results[name] = []
    return results


def _print_results(results: dict[str, list[YouTubeVideo]], hours: float) -> None:
    print(f"Videos published in the last {hours:g} hours:\n")
    total = 0
    for channel_name, videos in results.items():
        print(f"## {channel_name} ({len(videos)} new)")
        if not videos:
            print("  (none)\n")
            continue
        for v in videos:
            print(f"  - {v.title}")
            print(f"    {v.url}")
            print(f"    {v.published_at.isoformat()}")
        print()
        total += len(videos)
    print(f"Total: {total} video(s)")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        description="Fetch recent YouTube videos via channel RSS feeds."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="JSON file with channel list (default: config/youtube_channels.json)",
    )
    parser.add_argument(
        "--channel",
        action="append",
        dest="channels",
        help="Channel id, @handle, or channel URL (can repeat)",
    )
    parser.add_argument(
        "--hours",
        type=float,
        default=24.0,
        help="Only include videos published within this many hours (default: 24)",
    )
    args = parser.parse_args(argv)

    if args.channels:
        channels = [{"name": c, "channel_id": c} for c in args.channels]
    else:
        channels = load_channel_ids_from_config(args.config)

    results = fetch_recent_videos_for_channels(channels, hours=args.hours)
    _print_results(results, args.hours)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
