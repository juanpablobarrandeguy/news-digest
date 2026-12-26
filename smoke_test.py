"""Offline smoke test: synthetic feeds through the full pipeline, no network."""

import logging
import tempfile
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import json

from digest import archive, config, editor, fetch, health, render, state, summarize, video

logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")

FIX = Path("/tmp/fixtures")
FIX.mkdir(exist_ok=True)
now = datetime.now(timezone.utc)


def rss(title, items):
    entries = "".join(
        f"""  <item>
    <title>{t}</title>
    <link>{u}</link>
    <description><![CDATA[{d}]]></description>
    <pubDate>{format_datetime(now - timedelta(hours=h))}</pubDate>
  </item>"""
        for t, u, d, h in items
    )
    return f"""<?xml version="1.0"?><rss version="2.0"><channel>
<title>{title}</title><link>https://example.com</link><description>x</description>
{entries}
</channel></rss>"""


fixtures = {
    "ai.xml": rss("AI Feed", [
        ("Anthropic ships a new model tier", "https://ex.com/a1?utm_source=rss", "<p>The company announced &amp; released a new tier.</p>", 3),
        ("Old news nobody needs", "https://ex.com/old", "Stale item.", 200),
    ]),
    "tech.xml": rss("Tech Feed", [
        ("Chipmaker posts record quarter on AI demand", "https://ex.com/t1", "Revenue climbed sharply.", 6),
        ("New filesystem lands in the kernel", "https://ex.com/t2", "Merged after review.", 9),
        ("Anthropic ships a new model tier", "https://ex.com/a1", "Duplicate URL, different feed.", 4),
        ("Anthropic Ships a New Model Tier!", "https://ex.com/dupe", "Near-duplicate headline.", 5),
    ]),
    "nacional.xml": rss("Nacional Feed", [
        ("El Gobierno anunció cambios en el esquema cambiario", "https://ex.com/n1", "Medidas anunciadas el jueves.", 5),
        ("Paro de transporte afecta el AMBA", "https://ex.com/n2", "Servicios reducidos.", 8),
        ("El subte porteño suma frecuencias en la línea B", "https://ex.com/c1", "Anuncio del Gobierno de la Ciudad.", 4),
        ("Belgrano le ganó a Talleres en Córdoba", "https://ex.com/n3", "Fútbol.", 6),
        ("Se acaba el plazo para el monotributo", "https://ex.com/n4", "Vence el lunes.", 7),
        ("Dólar hoy y dólar blue, EN VIVO", "https://ex.com/economia/dolar/hoy", "Minuto a minuto.", 2),
        ("La Selección juega en el Monumental", "https://ex.com/deportes/futbol/seleccion", "Amistoso.", 3),
    ]),
    "world.xml": rss("World Feed", [
        ("Central bank holds rates steady", "https://ex.com/w1", "Policymakers cited inflation.", 7),
        ("Trade talks resume after long pause", "https://ex.com/w2", "Negotiators met in Geneva.", 12),
    ]),
}
for name, body in fixtures.items():
    (FIX / name).write_text(body, encoding="utf-8")

config.FEEDS = [
    {"name": "AI Feed", "url": str(FIX / "ai.xml"), "category": "ai", "weight": 1.2},
    {"name": "Tech Feed", "url": str(FIX / "tech.xml"), "category": "tech", "weight": 1.0},
    {"name": "Nacional Feed", "url": str(FIX / "nacional.xml"), "category": "nacional", "weight": 1.0},
    {"name": "World Feed", "url": str(FIX / "world.xml"), "category": "world", "weight": 1.1},
]
config.LLM_PROVIDER = "none"
config.STATE_PATH = "/tmp/seen.json"
Path(config.STATE_PATH).unlink(missing_ok=True)  # start from a clean slate

print("\n=== run 1: empty state ===")
seen = state.prune(state.load())
buckets = fetch.build_candidates(set(seen))
buckets = summarize.summarize(buckets)

for key in config.SECTION_ORDER:
    for a in buckets.get(key, []):
        print(f"  [{key}] {a.title}  <- {a.source}")

assert not any(a.title == "Old news nobody needs" for v in buckets.values() for a in v), \
    "stale item leaked past the lookback window"
urls = [a.key for v in buckets.values() for a in v]
assert len(urls) == len(set(urls)), "duplicate URLs in output"
keys = [k for v in buckets.values() for a in v for k in a.state_keys]
assert len([a for v in buckets.values() for a in v if "Anthropic" in a.title]) == 1, \
    "near-duplicate headline not collapsed"
ai_titles = [a.title for a in buckets["ai"]]
assert any("Chipmaker" in t for t in ai_titles), "AI keyword promotion failed"
assert fetch.canonical_url("https://www.ex.com/a1?utm_source=rss") == "https://ex.com/a1", "url canonicalization failed"

assert len(buckets["nacional"]) == 4, "nacional section did not populate"
assert not any("Dólar hoy" in a.title or "Selección" in a.title for v in buckets.values() for a in v), \
    "excluded topics (dólar, deportes) leaked into the digest"
assert [a.title for a in buckets["caba"]] == ["El subte porteño suma frecuencias en la línea B"], \
    f"CABA keyword routing wrong: {[a.title for a in buckets['caba']]}"
assert not any("Gobierno" in a.title for a in buckets["ai"]), "nacional item leaked into AI"

html_out = render.render_html(buckets, now)
text_out = render.render_text(buckets, now)
assert "Read more" in html_out and "https://ex.com/w1" in text_out
assert "Argentina" in html_out and "https://ex.com/n1" in text_out
assert "CABA" in html_out and "https://ex.com/c1" in text_out
Path("/tmp/preview.html").write_text(html_out, encoding="utf-8")
print(f"\n  subject: {render.subject(buckets, now)}")
print(f"  html: {len(html_out)} bytes -> /tmp/preview.html")

print("\n=== editor: picks by id, rejects foreign ids, tops up short sections ===")
pools = fetch.build_candidates(set(), per_section=10)
world_ids, nacional_ids = [], []


def fake_llm(system, user):
    # ids are assigned in SECTION_ORDER; find them by headline
    ids = {}
    for line in user.splitlines():
        if line.startswith("["):
            ids[line.split("] ", 1)[1].split(": ", 1)[1].split(" — ")[0]] = int(line[1:line.index("]")])
    return json.dumps({
        "world": [ids["Trade talks resume after long pause"]],
        "nacional": [ids["Paro de transporte afecta el AMBA"], ids["Trade talks resume after long pause"], 999],
    })


picked = editor.pick(pools, fake_llm)
assert picked["world"][0].title == "Trade talks resume after long pause", "editor order ignored"
assert len(picked["world"]) == 2, "editor did not top up from ranking"
assert picked["nacional"][0].title == "Paro de transporte afecta el AMBA"
assert all(a.category == "nacional" for a in picked["nacional"]), "editor accepted an id from another section"
assert len(picked["ai"]) == len(pools["ai"][:5]), "section absent from the answer should fall back to ranking"

health.reset()
broken = editor.pick(pools, lambda s, u: "not json at all")
assert sum(len(v) for v in broken.values()) > 0 and health.notices(), "editor failure should degrade with a notice"
html_notice = render.render_html(broken, now, "", health.notices())
assert "Avisos" in html_notice and "relevancia" in html_notice
print(f"  ok, notice: {health.notices()[0]}")
health.reset()

state.save(state.record(seen, keys))

print("\n=== run 2: same feeds, state populated ===")
seen2 = state.prune(state.load())
buckets2 = fetch.build_candidates(set(seen2))
total2 = sum(len(v) for v in buckets2.values())
assert total2 == 0, f"expected zero repeats, got {total2}"
print(f"  {len(seen2)} urls remembered, {total2} new stories -> send skipped")

print("\n=== archive and weekly video topics ===")
config.ARCHIVE_DIR = tempfile.mkdtemp()
archive.save(buckets, now)
archive.save({"tech": buckets["tech"][:1]}, now)  # a rerun must not erase the day
archive.save(buckets, now - timedelta(days=2))    # same stories on another day
archive.save(buckets, now - timedelta(days=30))   # outside the window
week = archive.load_recent(now)
assert len(week) == len(urls), f"expected {len(urls)} archived stories, got {len(week)}"
assert all(s["day"] == now.date().isoformat() for s in week), "repeat kept from the older day"
assert {s["section"] for s in week} == {k for k, v in buckets.items() if v}


def fake_scores(system, user):
    return """```json
{"picks": [{"id": 1, "score": 40, "title": "B", "hook": "h", "question": "q"},
 {"id": 0, "score": 90, "title": "A", "hook": "<b>h</b>", "question": "q", "url": "https://fake"},
 {"id": 99, "score": 99}, {"id": "x"}]}
```"""


picks = video.choose(week, fake_scores)
assert [p.title for p in picks] == ["A", "B"], "bad ids kept or wrong order"
assert picks[0].url == week[0]["url"], "link did not come from the archive"
assert "<b>h</b>" not in video.render_html(picks, len(week)), "model text not escaped"
health.reset()
fallback = video.choose(week, lambda s, u: "not json at all", limit=3)
assert len(fallback) == 3 and health.notices(), "scoring failure should degrade with a notice"
assert "Avisos" in video.render_html(fallback, len(week), health.notices())
health.reset()
print(f"  {len(week)} stories archived, {len(picks)} picks")

print("\nALL CHECKS PASSED")
