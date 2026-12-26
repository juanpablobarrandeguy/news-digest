"""Score the week's stories as video topics and render the Sunday email.

Suggests a hook and a question for each story. The opinion is Juan's: the
model is told not to supply one. If the LLM fails, the email still goes out
with the most recent stories, unscored.
"""

import json
import logging
import re
from dataclasses import dataclass

from . import config, health
from .render import ACCENT, FONT, INK, MUTED, RULE, _esc, _notices_html

log = logging.getLogger(__name__)


@dataclass
class Pick:
    title: str
    url: str
    source: str
    day: str
    summary: str
    score: int | None = None
    hook: str = ""
    question: str = ""


_SYSTEM = (
    "You help choose topics for a Spanish-language YouTube and TikTok channel "
    "about AI and technology, narrated by an infrastructure engineer. For each "
    "story you pick, return:\n"
    "- score (0-100): how well it would hold a general audience on video. Be "
    "harsh. Reward a strange or surprising story, clear stakes and something to "
    "show on screen. Punish funding rounds, minor releases and product marketing.\n"
    "- title: a clear headline in Spanish, under 90 characters.\n"
    "- hook: the opening line of the video, in Spanish, under 20 words. Use only "
    "facts present in the story. Never exaggerate or invent.\n"
    "- question: one open question in Spanish that the narrator should answer "
    "with his own opinion. Do not suggest an answer.\n\n"
    "If several stories cover the same event, pick only one. Do not include URLs.\n"
    "Respond with ONLY a JSON object, no prose and no markdown fences, shaped as "
    '{"picks": [{"id": 0, "score": 0, "title": "", "hook": "", "question": ""}]}'
)


def _prompt(stories: list[dict], limit: int) -> str:
    lines = [f"Pick the best {limit} stories, or fewer if the week was weak.", ""]
    for idx, story in enumerate(stories):
        lines.append(f"[{idx}] ({story.get('source', '')}, {story.get('day', '')}) {story.get('title', '')}")
        lines.append(f"     {(story.get('paragraph') or '')[:500]}")
    return "\n".join(lines)


def _parse(raw: str) -> list[dict]:
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    data = json.loads(match.group(0)) if match else {}
    picks = data.get("picks", [])
    return [p for p in picks if isinstance(p, dict)] if isinstance(picks, list) else []


def _base(story: dict) -> Pick:
    return Pick(
        title=story.get("title", ""),
        url=story["url"],  # always the stored link, never one from the model
        source=story.get("source", ""),
        day=story.get("day", ""),
        summary=story.get("paragraph", ""),
    )


def choose(stories: list[dict], llm_call=None, limit: int | None = None) -> list[Pick]:
    limit = limit or config.VIDEO_MAX_PICKS
    if llm_call and stories:
        try:
            picks: dict[int, Pick] = {}
            for item in _parse(llm_call(_SYSTEM, _prompt(stories, limit))):
                try:
                    idx, score = int(item["id"]), int(item["score"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not 0 <= idx < len(stories) or idx in picks:
                    continue
                pick = _base(stories[idx])
                pick.score = max(0, min(score, 100))
                pick.title = str(item.get("title") or pick.title).strip()
                pick.hook = str(item.get("hook") or "").strip()
                pick.question = str(item.get("question") or "").strip()
                picks[idx] = pick
            if picks:
                return sorted(picks.values(), key=lambda p: -p.score)[:limit]
            log.warning("video: the model returned no usable picks")
            health.warn("La IA no puntuó ninguna noticia; van las más recientes, sin puntaje.")
        except Exception as exc:  # noqa: BLE001 — degrade, don't block the email
            log.warning("video: scoring failed (%s)", exc)
            health.warn("Falló el puntaje con IA; van las noticias más recientes, sin puntaje.")
    return [_base(s) for s in stories[:limit]]


def _meta(pick: Pick) -> str:
    score = f"{pick.score}/100 · " if pick.score is not None else ""
    return f"{score}{pick.source} · {pick.day}"


def render_text(picks: list[Pick], total: int, notices: list[str] | None = None) -> str:
    lines = ["PARA VIDEO", "=" * 10, f"{len(picks)} de {total} noticias de la semana. Elegí 3.", ""]
    for number, pick in enumerate(picks, 1):
        lines.append(f"{number}. {pick.title}")
        lines.append(f"   [{_meta(pick)}]")
        if pick.hook:
            lines.append(f"   Gancho: {pick.hook}")
        if pick.question:
            lines.append(f"   Tu opinión: {pick.question}")
        lines.extend([f"   {pick.summary}", f"   {pick.url}", ""])
    if notices:
        lines.extend(["AVISOS", *(f"- {n}" for n in notices)])
    return "\n".join(lines)


def render_html(picks: list[Pick], total: int, notices: list[str] | None = None) -> str:
    cards = []
    for number, pick in enumerate(picks, 1):
        hook = (f'<div style="font-size:15px;line-height:1.5;padding-bottom:6px;">'
                f'<b>Gancho:</b> {_esc(pick.hook)}</div>') if pick.hook else ""
        question = (f'<div style="font-size:15px;line-height:1.5;padding-bottom:8px;">'
                    f'<b>Tu opinión:</b> {_esc(pick.question)}</div>') if pick.question else ""
        cards.append(f"""
        <tr><td style="padding:20px 0;border-bottom:1px solid {RULE};font-family:{FONT};color:{INK};">
          <div style="font-size:12px;color:{MUTED};padding-bottom:6px;">{_esc(_meta(pick))}</div>
          <div style="font-size:18px;line-height:1.35;font-weight:600;padding-bottom:8px;">
            {number}. {_esc(pick.title)}</div>
          {hook}{question}
          <div style="font-size:14px;line-height:1.55;color:{MUTED};">{_esc(pick.summary)}</div>
          <div style="padding-top:10px;"><a href="{_esc(pick.url)}"
             style="font-size:14px;color:{ACCENT};text-decoration:none;">Leer la nota &rarr;</a></div>
        </td></tr>""")
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Para video</title></head>
<body style="margin:0;padding:0;background:#f4f5f7;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
         style="background:#f4f5f7;padding:24px 12px;"><tr><td align="center">
    <table role="presentation" width="640" cellpadding="0" cellspacing="0" border="0"
           style="max-width:640px;width:100%;background:#ffffff;border-radius:10px;padding:32px 30px;">
      <tr><td style="border-bottom:2px solid {INK};font-family:{FONT};">
        <div style="font-size:24px;font-weight:700;color:{INK};">Para video</div>
        <div style="font-size:13px;color:{MUTED};padding:6px 0 12px 0;">
          {len(picks)} de {total} noticias de la semana. Elegí 3.</div>
      </td></tr>{"".join(cards)}{_notices_html(notices or [])}
    </table>
  </td></tr></table>
</body></html>"""
