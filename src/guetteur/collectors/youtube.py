from __future__ import annotations
import logging
from datetime import datetime, timezone
import feedparser
from .base import Collector, RawItem, file_fetch_interval

log = logging.getLogger("guetteur.collectors.youtube")


class YoutubeCollector(Collector):
    FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
    FEED_LIMIT = 15

    def iter_fetch(self):
        if self.source.max_items and self.source.max_items > self.FEED_LIMIT:
            entries = self._playlist_entries(self.source.max_items)
        else:
            r = self.client.get(self.FEED.format(self.source.channel_id))
            r.raise_for_status()
            entries = feedparser.parse(r.content).entries
            if self.source.max_items:
                entries = entries[:self.source.max_items]
        for e in entries:
            video_id = e.get("yt_videoid") or e.get("id")
            desc = e.get("summary") or e.get("description", "")
            text = desc
            if self.source.transcript:
                tr = self._transcript(video_id or "")
                if tr:
                    text = f"{desc}\n\nTRANSCRIPT:\n{tr}"
            published = self._published(e)
            url = e.get("link") or e.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}"
            item = RawItem(url=url, title=e.get("title", ""), author=e.get("author") or e.get("uploader"),
                           published_at=published, content_text=text, kind="video")
            if self.matches_filter(item):
                yield item

    def _playlist_entries(self, limit: int) -> list[dict]:
        import yt_dlp

        playlist_id = f"UU{self.source.channel_id[2:]}"
        options = {"extract_flat": "in_playlist", "playlistend": limit, "quiet": True,
                   "no_warnings": True, "skip_download": True}
        with yt_dlp.YoutubeDL(options) as downloader:
            playlist = downloader.extract_info(
                f"https://www.youtube.com/playlist?list={playlist_id}", download=False
            )
        return playlist.get("entries") or []

    @staticmethod
    def _published(entry) -> datetime | None:
        if entry.get("published"):
            return datetime.fromisoformat(entry["published"])
        if entry.get("upload_date"):
            return datetime.strptime(entry["upload_date"], "%Y%m%d").replace(tzinfo=timezone.utc)
        return None

    def _transcript(self, video_id: str) -> str:
        if not video_id:
            return ""
        try:
            from youtube_transcript_api import YouTubeTranscriptApi
            with file_fetch_interval():
                segs = YouTubeTranscriptApi().fetch(video_id, languages=self.source.transcript_languages)
            return " ".join(s.text for s in segs)
        except Exception:
            log.warning("failed to fetch transcript for video %s", video_id, exc_info=True)
            return ""
