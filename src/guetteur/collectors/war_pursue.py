from __future__ import annotations

import csv
import io
import logging
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from .base import Collector, RawItem

log = logging.getLogger("guetteur.collectors.war_pursue")


class WarPursueCollector(Collector):
    """Read PURSUE records from the Department of War's public CSV table."""

    def fetch(self) -> list[RawItem]:
        response = self.client.get(self.source.url)
        response.raise_for_status()
        rows = list(csv.DictReader(io.StringIO(response.text)))

        release_values = parse_qs(urlparse(self.source.url).query).get("release", [])
        release_dates = sorted({
            parsed
            for row in rows
            if (parsed := self._release_date(row.get("Release Date", ""))) is not None
        })
        if release_values:
            try:
                release_index = int(release_values[0]) - 1
            except ValueError:
                release_index = -1
            selected_date = release_dates[release_index] if 0 <= release_index < len(release_dates) else None
        else:
            selected_date = release_dates[-1] if release_dates else None

        items = []
        seen = set()
        for row in rows:
            published_at = self._release_date(row.get("Release Date", ""))
            url = row.get("PDF | Image Link", "").strip()
            if (
                published_at != selected_date
                or row.get("Type", "").strip().upper() != "PDF"
                or not url.startswith("https://")
                or url in seen
            ):
                continue
            seen.add(url)
            description = row.get("Description Blurb", "").strip()
            try:
                document_text = self.fetch_page_text(url)
            except Exception:
                log.warning("failed to extract PURSUE document %s", url, exc_info=True)
                document_text = ""
            content = "\n\n".join(part for part in (description, document_text) if part)
            item = RawItem(
                url=url,
                title=row.get("Title", "").strip() or url,
                published_at=published_at,
                content_text=content,
                kind="pdf",
            )
            if content and self.matches_filter(item):
                items.append(item)
            if len(items) >= (self.source.max_items or 40):
                break
        return items

    @staticmethod
    def _release_date(value: str) -> datetime | None:
        try:
            return datetime.strptime(value.strip(), "%m/%d/%y")
        except ValueError:
            return None