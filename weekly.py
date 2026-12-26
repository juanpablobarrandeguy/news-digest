#!/usr/bin/env python3
"""On Sundays, email the week's best video topics from the daily archive.

    python weekly.py              # sends once per Sunday, does nothing otherwise
    VIDEO_FORCE=1 python weekly.py  # send now, whatever the day
    DRY_RUN=1 python weekly.py    # print to stdout, don't send

Runs after run.py in the same workflow, so it shares its punctual external
trigger and its backups. state/last_weekly.txt stops the later runs.
"""

import logging
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from digest import archive, config, health, llm, send, state, video

SUNDAY = 6


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    log = logging.getLogger("weekly")
    now = datetime.now(ZoneInfo(config.TIMEZONE))
    today = now.date().isoformat()

    if not (config.VIDEO_FORCE or config.DRY_RUN):
        if now.weekday() != SUNDAY:
            log.info("not Sunday — nothing to do")
            return 0
        if state.last_sent(config.LAST_WEEKLY_PATH) == today:
            log.info("video topics for %s already sent — nothing to do", today)
            return 0

    stories = [s for s in archive.load_recent(now, config.VIDEO_DAYS)
               if s.get("section") in config.VIDEO_SECTIONS]
    if not stories:
        log.warning("the archive has no stories for this week — skipping send")
        return 0

    picks = video.choose(stories, llm.call if llm.is_enabled() else None)
    notices = health.notices()
    send.send(
        f"Para video — {now.strftime('%d/%m')} ({len(picks)} temas)",
        video.render_text(picks, len(stories), notices),
        video.render_html(picks, len(stories), notices),
    )
    if not config.DRY_RUN:
        state.mark_sent(today, config.LAST_WEEKLY_PATH)

    log.info("done: %d picks from %d stories", len(picks), len(stories))
    return 0


if __name__ == "__main__":
    sys.exit(main())
