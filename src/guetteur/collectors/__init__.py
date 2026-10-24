from .base import Collector, RawItem
from .html import HtmlListCollector
from .rss import RssCollector
from .youtube import YoutubeCollector

REGISTRY = {"rss": RssCollector, "html_list": HtmlListCollector, "youtube_channel": YoutubeCollector}


def build_collector(source, cfg) -> Collector:
    return REGISTRY[source.type](source, cfg)
