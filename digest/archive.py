"""Daily history of what the digest covered, one JSON file per day.

archive/2026-12-26.json holds title, paragraph, source, link and section for
every story in that day's email. weekly.py reads the last seven to suggest
video topics. Files are committed back to the repo by the workflow, same as
the seen store.
"""

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config
from .fetch import Article, canonical_url

log = logging.getLogger(__name__)


def _day_path(day: date, root: str | None = None) -> Path:
    return Path(root or config.ARCHIVE_DIR) / f"{day.isoformat()}.json"


def _read(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("could not read %s (%s) — skipping it", path, exc)
        return []
    return [s for s in data if isinstance(s, dict) and s.get("url")] if isinstance(data, list) else []


def _to_dict(article: Article, section: str) -> dict:
    return {
        "title": article.title,
        "paragraph": article.paragraph,
        "source": article.source,
        "url": article.url,
        "section": section,
        "published": article.published.isoformat(),
    }


def save(buckets: dict[str, list[Article]], now: datetime, root: str | None = None) -> Path:
    """Write today's stories. A second run on the same day adds, never erases."""
    path = _day_path(now.date(), root)
    stories = {canonical_url(s["url"]): s for s in _read(path)}
    for section, items in buckets.items():
        for article in items:
            stories[article.key] = _to_dict(article, section)

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(list(stories.values()), ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    log.info("archive: %d stories in %s", len(stories), path)
    return path


def load_recent(now: datetime, days: int = 7, root: str | None = None) -> list[dict]:
    """Stories from the last `days` days, newest day first, without repeats."""
    out: dict[str, dict] = {}
    for offset in range(days):
        day = now.date() - timedelta(days=offset)
        for story in _read(_day_path(day, root)):
            out.setdefault(canonical_url(story["url"]), {**story, "day": day.isoformat()})
    return list(out.values())
