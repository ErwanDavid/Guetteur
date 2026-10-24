from __future__ import annotations
import logging
from datetime import datetime, timezone
import feedparser
import trafilatura
from .base import Collector, RawItem

log = logging.getLogger("guetteur.collectors.rss")


def _dt(entry) -> datetime | None:
    t = entry.get("published_parsed") or entry.get("updated_parsed")
    return datetime(*t[:6], tzinfo=timezone.utc) if t else None


class RssCollector(Collector):
    def fetch(self) -> list[RawItem]:
        r = self.client.get(self.source.url)
        r.raise_for_status()
        feed = feedparser.parse(r.content)
        items = []
        entries = feed.entries[:self.source.max_items] if self.source.max_items else feed.entries
        for e in entries:
            body = ""
            if e.get("content"):
                body = e.content[0].value
            body = body or e.get("summary", "")
            text = trafilatura.extract(f"<html><body>{body}</body></html>") or body
            # Feeds often carry only an excerpt: fetch the full page when short.
            if len(text) < 1500 and e.get("link"):
                try:
                    text = self.fetch_page_text(e.link) or text
                except Exception:
                    log.warning("failed to fetch full article %s", e.link, exc_info=True)
            item = RawItem(url=e.link, title=e.get("title", ""), author=e.get("author"),
                           published_at=_dt(e), content_text=text)
            if self.matches_filter(item):
                items.append(item)
        return items
