"""Build the hold-out's two review pages (NEU-3038, D-3038.8, D-3038.9).

It reads files only: no database, no network, no model. Run it in the container and open the
page from `file://` (`htmlcov/` is bind-mounted and gitignored):

    task shell
    python scripts/build_holdout_review.py stories --rows spike-data/holdout/window.jsonl \
        --pool spike-data/holdout/pool.jsonl --labels spike-data/holdout/opus.labels.jsonl \
        --window 2026-12-07..<E> > htmlcov/holdout-stories.html
    python scripts/build_holdout_review.py events --rows spike-data/holdout/window.jsonl \
        --stories spike-data/holdout/stories_rulings.json \
        --events spike-data/holdout/opus.events.jsonl > htmlcov/holdout-events.html

**`stories`** (pass 1): every pooled story in fetch order, with its text, every retrieved
candidate in retrieval order and Opus's proposal. Tom rules the film (or no tracked film) and,
where a film is ruled, production news. A story starts unruled; `a` (or the button) takes
Opus's proposal for the current story and moves to the next unruled one, `j`/`k` move. The
page never says which run published a story or why it was pooled: it is given the pool's URLs
only. The download (`stories_rulings.json`) stays disabled until every story is ruled.

**`events`** (pass 2): the stories Tom ruled should-publish, by film, in date order, each with
Opus's event slug. Tom merges and splits by editing slugs. A film with one such story needs no
ruling; every other film needs its groups confirmed, and editing a slug unconfirms it. The
download (`event_rulings.json`) stays disabled until every such film is confirmed.

Rulings autosave to the browser's localStorage. Story text comes from feeds, so every row is
rendered here, escaped, and the page's script only wires up the controls.
"""

# ruff: noqa: E501  -- this module is mostly embedded HTML/CSS/JS

import argparse
import hashlib
import html
import json
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

Row = Mapping[str, Any]

STORIES_KEY = "backlotter-holdout-stories-v1"
EVENTS_KEY = "backlotter-holdout-events-v1"


def store_key(base: str, *parts: object) -> str:
    """A storage key for one build of a page: a page rebuilt over other stories starts clean,
    rather than showing rulings saved against another pool."""
    digest = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:12]
    return f"{base}-{digest}"


def _e(value: object) -> str:
    """`value` as text, escaped for an element body or a quoted attribute."""
    return html.escape("" if value is None else str(value), quote=True)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Split on newlines only: `splitlines` also breaks on U+2028, which story text holds."""
    return [json.loads(line) for line in path.read_text().split("\n") if line.strip()]


def _link(url: object) -> str:
    """The story's URL as a link, or as plain text when it is not http(s): a feed could carry
    a `javascript:` URL, which one click on an `href` would run."""
    text = "" if url is None else str(url)
    if urlparse(text).scheme in ("http", "https"):
        return f'<a class="src" href="{_e(text)}" target="_blank" rel="noopener">{_e(text)}</a>'
    return f'<span class="src">{_e(text)}</span>'


def _film_label(c: Row) -> str:
    return f"{c.get('title')} ({c['year']})" if c.get("year") else str(c.get("title"))


def _header(row: Row, number: int) -> str:
    return (
        f'<div class="top">#{number} · {_e(row.get("source"))} · '
        f"{_e(str(row.get('fetched_at') or '')[:10])}</div>"
        f'<h3 class="headline">{_e(row.get("title"))}</h3>'
        f'<p class="dek">{_e(row.get("dek"))}</p>'
        f"{_link(row.get('url'))}"
    )


# --- Pass 1: stories (D-3038.8) -------------------------------------------------------------


def _proposal(label: Row | None, names: Mapping[str, str]) -> str:
    if not label:
        return '<div class="opus">Opus: <i>no proposal</i></div>'
    film = label.get("film_id")
    news = label.get("production_news")
    shown = "production news" if news is True else "not production news" if news is False else "—"
    return (
        '<div class="opus">Opus: '
        f"<b>{_e(names.get(film, 'no tracked film') if film else 'no tracked film')}</b>"
        f"{' · ' + _e(shown) if film else ''}</div>"
    )


def _story_card(row: Row, label: Row | None, number: int) -> str:
    url = str(row["url"])
    name = f"film-{number}"
    names = {str(c["film_id"]): _film_label(c) for c in row.get("candidates") or []}
    options = "".join(
        "<tr>"
        f'<td><label><input type="radio" name="{name}" value="{_e(c["film_id"])}"'
        f' data-tmdb="{_e(c.get("tmdb_id"))}"> {_e(_film_label(c))}</label></td>'
        f"<td>{_e(c.get('director') or '—')}</td>"
        f"<td>{_e(', '.join(list(c.get('cast') or [])[:4]) or '—')}</td>"
        f"<td>{_e(c.get('collection') or '')}</td>"
        "</tr>"
        for c in row.get("candidates") or []
    )
    film = (label or {}).get("film_id")
    news = (label or {}).get("production_news")
    return (
        f'<article class="card" data-url="{_e(url)}" data-story-id="{_e(row.get("story_id"))}"'
        # No proposal leaves nothing to take: the story must be ruled by hand (D-3038.8).
        f' data-opus-film="{_e("" if not label else film or "none")}"'
        f' data-opus-news="{_e("" if not film or news is None else str(news).lower())}">'
        f"{_header(row, number)}"
        f"{_proposal(label, names)}"
        '<table class="cands"><thead><tr><th>film</th><th>director</th><th>cast</th>'
        f"<th>collection</th></tr></thead><tbody>{options}"
        f'<tr><td colspan="4"><label><input type="radio" name="{name}" value="none">'
        " no tracked film</label></td></tr></tbody></table>"
        '<div class="controls">'
        f'<span class="news">production news <label><input type="radio" name="news-{number}"'
        f' value="true"> yes</label> <label><input type="radio" name="news-{number}"'
        ' value="false"> no</label></span>'
        '<button type="button" class="accept">take Opus (a)</button>'
        '<input class="note" placeholder="note (optional)" autocomplete="off">'
        "</div></article>"
    )


def build_stories_page(
    rows: Sequence[Row], pool: Sequence[str], labels: Sequence[Row], *, window: str | None
) -> str:
    """The pass-1 page. `pool` is the pooled URLs only, so nothing about why a story was
    pooled can reach the page. Pure."""
    by_url = {r["url"]: r for r in rows}
    opus = {lab["url"]: lab for lab in labels}
    pooled = sorted((by_url[u] for u in pool), key=lambda r: r["fetched_at"])
    body = "".join(_story_card(r, opus.get(r["url"]), n) for n, r in enumerate(pooled, 1))
    key = store_key(STORIES_KEY, window, [r["url"] for r in pooled])
    config = json.dumps({"storeKey": key, "window": window}).replace("</", "<\\/")
    return (
        _STORIES_TEMPLATE.replace("/*__CONFIG__*/null", config)
        .replace("<!--__BODY__-->", body)
        .replace("__COUNT__", str(len(pooled)))
    )


# --- Pass 2: events (D-3038.9) --------------------------------------------------------------


def build_events_page(
    rows: Sequence[Row], rulings: Sequence[Row], events: Sequence[Row], *, window: str | None
) -> str:
    """The pass-2 page: should-publish stories by film, each with Opus's slug. Pure."""
    by_url = {r["url"]: r for r in rows}
    slug = {u: e["event"] for e in events for u in e["urls"]}
    by_film: dict[str, list[Row]] = defaultdict(list)
    for r in rulings:
        if r["should_publish"]:
            by_film[r["film_id"]].append(by_url[r["url"]])
    sections = []
    for film_id, stories in sorted(by_film.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        stories = sorted(stories, key=lambda r: r.get("published_at") or r["fetched_at"])
        film = next(c for c in stories[0]["candidates"] if c["film_id"] == film_id)
        single = len(stories) == 1
        cards = "".join(
            f'<div class="card" data-url="{_e(r["url"])}">'
            f"{_header(r, n)}"
            f'<label class="beat">event <input list="dl-{_e(film_id)}"'
            f' value="{_e(slug.get(r["url"], "only-story" if single else ""))}"'
            ' autocomplete="off"></label></div>'
            for n, r in enumerate(stories, 1)
        )
        confirm = "" if single else '<button type="button" class="confirm">confirm groups</button>'
        sections.append(
            f'<section class="film" data-film="{_e(film_id)}"'
            f' data-tmdb="{_e(film.get("tmdb_id"))}" data-single="{str(single).lower()}">'
            f"<h2>{_e(_film_label(film))}</h2>"
            f'<div class="fmeta">{len(stories)} should-publish stor{"y" if single else "ies"}'
            f"{' · one event, nothing to rule' if single else ''}</div>"
            f'<div class="chips"></div><datalist id="dl-{_e(film_id)}"></datalist>'
            f'<div class="cards">{cards}</div>'
            f"{confirm}"
            "</section>"
        )
    key = store_key(
        EVENTS_KEY, window, sorted((r["url"], r["film_id"]) for r in rulings if r["should_publish"])
    )
    config = json.dumps({"storeKey": key, "window": window}).replace("</", "<\\/")
    return (
        _EVENTS_TEMPLATE.replace("/*__CONFIG__*/null", config)
        .replace("<!--__BODY__-->", "".join(sections))
        .replace("__COUNT__", str(sum(1 for s in by_film.values() if len(s) > 1)))
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="page", required=True)
    st = sub.add_parser("stories")
    st.add_argument("--rows", type=Path, required=True)
    st.add_argument("--pool", type=Path, required=True)
    st.add_argument("--labels", type=Path, required=True, help="Opus's labels")
    st.add_argument("--window", default=None)
    ev = sub.add_parser("events")
    ev.add_argument("--rows", type=Path, required=True)
    ev.add_argument("--stories", type=Path, required=True, help="the pass-1 download")
    ev.add_argument("--events", type=Path, required=True, help="Opus's regrouped events")
    args = parser.parse_args(argv)
    rows = read_jsonl(args.rows)
    if args.page == "stories":
        pool = [p["url"] for p in read_jsonl(args.pool)]
        page = build_stories_page(rows, pool, read_jsonl(args.labels), window=args.window)
        print(f"{len(pool)} pooled stories", file=sys.stderr)
    else:
        download = json.loads(args.stories.read_text())
        page = build_events_page(
            rows, download["rulings"], read_jsonl(args.events), window=download.get("window")
        )
    sys.stdout.buffer.write(page.encode("utf-8"))
    sys.stdout.buffer.flush()


_STYLE = r"""<style>
  :root { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { margin: 0; background: #f4f5f7; color: #1a1a1a; }
  header { position: sticky; top: 0; background: #fff; border-bottom: 1px solid #ddd;
    padding: 10px 16px; display: flex; gap: 12px; align-items: center; flex-wrap: wrap; z-index: 10; }
  header .grow { flex: 1; }
  .stats { font-size: 13px; color: #444; }
  button, select, input { font-size: 14px; }
  button { padding: 5px 10px; border: 1px solid #bbb; border-radius: 6px; background: #fff; cursor: pointer; }
  button.primary { background: #1f6feb; color: #fff; border-color: #1f6feb; font-weight: 600; }
  button:disabled { opacity: 0.45; cursor: not-allowed; }
  main { padding: 16px; max-width: 1020px; margin: 0 auto; display: flex; flex-direction: column; gap: 10px; }
  .card { background: #fff; border: 1px solid #e0e0e0; border-left: 4px solid #f59e0b;
    border-radius: 8px; padding: 12px 14px; }
  .card.done { border-left-color: #16a34a; }
  .card.current { box-shadow: 0 0 0 2px #1f6feb; }
  .hide-done .card.done { display: none; }
  .top { font-size: 12px; color: #666; }
  .headline { margin: 2px 0 4px; font-size: 15px; line-height: 1.35; }
  .dek { font-size: 13px; color: #333; line-height: 1.45; margin: 0 0 6px; }
  .src { color: #1f6feb; font-size: 12px; word-break: break-all; }
  .opus { font-size: 13px; margin: 6px 0; padding: 4px 8px; background: #eef2ff; border-radius: 6px; }
  table.cands { border-collapse: collapse; margin: 6px 0; font-size: 12px; width: 100%; }
  table.cands th, table.cands td { text-align: left; padding: 3px 6px; border-bottom: 1px solid #eee; vertical-align: top; }
  table.cands th { color: #666; font-weight: 600; }
  .controls { border-top: 1px dashed #ddd; padding-top: 8px; display: flex; gap: 12px; align-items: center; flex-wrap: wrap; font-size: 13px; }
  .news.off { opacity: 0.4; }
  .note { padding: 4px 8px; border: 1px solid #ccc; border-radius: 6px; flex: 1; min-width: 180px; }
  .saved { font-size: 12px; color: #16a34a; }
  .film { background: #fff; border: 1px solid #e0e0e0; border-left: 4px solid #f59e0b; border-radius: 8px; padding: 12px 14px; }
  .film.done { border-left-color: #16a34a; }
  .film h2 { margin: 0; font-size: 17px; }
  .fmeta { font-size: 12px; color: #666; margin-bottom: 6px; }
  .film .card { border-left-width: 5px; margin-bottom: 6px; }
  .chips { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 8px; }
  .chip { font-size: 11px; padding: 2px 9px; border-radius: 11px; font-weight: 600; border: 1px solid; }
  .beat input { padding: 4px 8px; border: 1px solid #bbb; border-radius: 6px; min-width: 260px; font-family: ui-monospace, Menlo, monospace; font-size: 12px; }
</style>"""

_STORIES_TEMPLATE = (
    r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Hold-out review, pass 1: stories</title>
"""
    + _STYLE
    + r"""
</head>
<body>
<header>
  <strong>Pass 1: film and production news</strong>
  <label><input type="checkbox" id="hide-done"> hide ruled</label>
  <span class="grow"></span>
  <span class="stats" id="stats">__COUNT__ left</span>
  <span class="saved" id="saved"></span>
  <button id="reset">Reset</button>
  <button class="primary" id="download" disabled>Download stories_rulings.json</button>
</header>
<main id="main">
<!--__BODY__-->
</main>
<script>
const CONFIG = /*__CONFIG__*/null;
let rulings = {};
try { rulings = JSON.parse(localStorage.getItem(CONFIG.storeKey) || "{}"); } catch (e) {}
const cards = Array.from(document.querySelectorAll("article.card"));
let current = 0;

function persist() {
  const el = document.getElementById("saved");
  try { localStorage.setItem(CONFIG.storeKey, JSON.stringify(rulings)); }
  catch (e) { el.style.color = "#dc2626"; el.textContent = "not saved: storage unavailable"; return; }
  el.textContent = "saved ✓";
  clearTimeout(persist.t); persist.t = setTimeout(() => el.textContent = "", 1000);
}
// A story is ruled when it has no tracked film, or a film and a production-news answer.
function isRuled(r) { return !!r && (r.film === "none" || (!!r.film && typeof r.news === "boolean")); }

function show(card) {
  const r = rulings[card.dataset.url] || {};
  card.querySelectorAll("table.cands input").forEach(i => i.checked = i.value === r.film);
  const hasFilm = !!r.film && r.film !== "none";
  card.querySelectorAll(".news input").forEach(i => {
    i.disabled = !hasFilm;
    i.checked = hasFilm && i.value === String(r.news);
  });
  card.querySelector(".news").classList.toggle("off", !hasFilm);
  card.querySelector(".note").value = r.note || "";
  card.classList.toggle("done", isRuled(r));
}
function stats() {
  const left = cards.filter(c => !isRuled(rulings[c.dataset.url])).length;
  document.getElementById("stats").textContent = left ? `${left} of ${cards.length} left` : `all ${cards.length} ruled`;
  document.getElementById("download").disabled = left > 0;
}
function read(card) {
  const film = card.querySelector("table.cands input:checked");
  const news = card.querySelector(".news input:checked");
  const r = rulings[card.dataset.url] || {};
  r.film = film ? film.value : "";
  r.tmdb = film && film.value !== "none" ? film.dataset.tmdb : null;
  r.news = r.film && r.film !== "none" && news ? news.value === "true" : null;
  r.note = card.querySelector(".note").value;
  rulings[card.dataset.url] = r;
}
function accept(card) {
  const film = card.dataset.opusFilm;
  if (!film) return false;
  const r = rulings[card.dataset.url] || { note: "" };
  r.film = film;
  const input = Array.from(card.querySelectorAll("table.cands input")).find(i => i.value === film);
  r.tmdb = input && film !== "none" ? input.dataset.tmdb : null;
  r.news = film !== "none" && card.dataset.opusNews ? card.dataset.opusNews === "true" : null;
  rulings[card.dataset.url] = r;
  return true;
}
function focusCard(i) {
  cards.forEach(c => c.classList.remove("current"));
  current = Math.max(0, Math.min(cards.length - 1, i));
  if (!cards.length) return;
  cards[current].classList.add("current");
  cards[current].scrollIntoView({ block: "center" });
}
function nextUnruled() {
  for (let k = 1; k <= cards.length; k++) {
    const i = (current + k) % cards.length;
    if (!isRuled(rulings[cards[i].dataset.url])) return focusCard(i);
  }
}
cards.forEach((card, i) => {
  show(card);
  const changed = () => { read(card); show(card); stats(); persist(); };
  card.querySelectorAll("table.cands input, .news input").forEach(r => r.onchange = changed);
  card.querySelector(".note").oninput = () => { read(card); persist(); };
  card.querySelector(".accept").disabled = !card.dataset.opusFilm;
  card.querySelector(".accept").onclick = () => { if (!accept(card)) return; show(card); stats(); persist(); focusCard(i); nextUnruled(); };
  card.onclick = () => { if (current !== i) { cards[current].classList.remove("current"); current = i; card.classList.add("current"); } };
});
document.addEventListener("keydown", e => {
  if (e.target.tagName === "INPUT" && e.target.type !== "radio") return;
  if (e.key === "a" && cards.length) { const c = cards[current]; if (accept(c)) { show(c); stats(); persist(); nextUnruled(); } }
  else if (e.key === "j") focusCard(current + 1);
  else if (e.key === "k") focusCard(current - 1);
});
document.getElementById("hide-done").onchange = e => document.getElementById("main").classList.toggle("hide-done", e.target.checked);
document.getElementById("download").onclick = () => {
  if (cards.some(c => !isRuled(rulings[c.dataset.url]))) return;
  const out = cards.map(c => {
    const r = rulings[c.dataset.url];
    const film = r.film === "none" ? null : r.film;
    return {
      url: c.dataset.url, story_id: c.dataset.storyId || null, film_id: film,
      film_tmdb_id: film && r.tmdb ? Number(r.tmdb) : null,
      production_news: film ? r.news : null, should_publish: !!film && r.news === true,
      note: r.note || null,
    };
  });
  const blob = new Blob([JSON.stringify({ window: CONFIG.window, rulings: out }, null, 2) + "\n"], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = "stories_rulings.json"; a.click();
};
document.getElementById("reset").onclick = () => {
  if (confirm("Discard every ruling on this page?")) { localStorage.removeItem(CONFIG.storeKey); location.reload(); }
};
stats();
focusCard(0);
</script>
</body>
</html>"""
)

_EVENTS_TEMPLATE = (
    r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Hold-out review, pass 2: events</title>
"""
    + _STYLE
    + r"""
</head>
<body>
<header>
  <strong>Pass 2: events</strong>
  <span class="grow"></span>
  <span class="stats" id="stats">__COUNT__ films to confirm</span>
  <span class="saved" id="saved"></span>
  <button id="reset">Reset</button>
  <button class="primary" id="download" disabled>Download event_rulings.json</button>
</header>
<main id="main">
<!--__BODY__-->
</main>
<script>
const CONFIG = /*__CONFIG__*/null;
let saved = { slugs: {}, confirmed: {} };
try { saved = Object.assign(saved, JSON.parse(localStorage.getItem(CONFIG.storeKey) || "{}")); } catch (e) {}
const films = Array.from(document.querySelectorAll("section.film"));

function persist() {
  const el = document.getElementById("saved");
  try { localStorage.setItem(CONFIG.storeKey, JSON.stringify(saved)); }
  catch (e) { el.style.color = "#dc2626"; el.textContent = "not saved: storage unavailable"; return; }
  el.textContent = "saved ✓";
  clearTimeout(persist.t); persist.t = setTimeout(() => el.textContent = "", 1000);
}
function hue(s) { let h = 0; for (const c of (s || "")) h = (h * 31 + c.charCodeAt(0)) % 360; return h; }
function esc(s) { return (s || "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function slugOf(card) { const v = saved.slugs[card.dataset.url]; return v !== undefined ? v : card.querySelector(".beat input").defaultValue; }
function isDone(film) { return film.dataset.single === "true" || !!saved.confirmed[film.dataset.film]; }

function paint(film) {
  const cards = Array.from(film.querySelectorAll(".card"));
  const counts = {};
  cards.forEach(card => {
    const s = slugOf(card).trim();
    card.querySelector(".beat input").value = slugOf(card);
    card.style.borderLeftColor = s ? `hsl(${hue(s)},55%,52%)` : "#dc2626";
    card.style.background = s ? `hsl(${hue(s)},72%,96%)` : "#fff";
    counts[s || "(none)"] = (counts[s || "(none)"] || 0) + 1;
  });
  film.querySelector(".chips").innerHTML = Object.entries(counts).sort((a, b) => b[1] - a[1])
    .map(([s, n]) => `<span class="chip" style="border-color:hsl(${hue(s)},55%,52%)">${esc(s)} · ${n}</span>`).join("");
  film.querySelector("datalist").innerHTML = Object.keys(counts).filter(s => s !== "(none)").map(s => `<option value="${esc(s)}">`).join("");
  film.classList.toggle("done", isDone(film));
  const btn = film.querySelector(".confirm");
  if (btn) btn.textContent = saved.confirmed[film.dataset.film] ? "confirmed ✓" : "confirm groups";
}
function stats() {
  const left = films.filter(f => !isDone(f)).length;
  const blank = films.some(f => Array.from(f.querySelectorAll(".card")).some(c => !slugOf(c).trim()));
  document.getElementById("stats").textContent = left ? `${left} films to confirm` : "all confirmed";
  document.getElementById("download").disabled = left > 0 || blank;
}
films.forEach(film => {
  paint(film);
  film.querySelectorAll(".card").forEach(card => {
    const input = card.querySelector(".beat input");
    input.oninput = () => { saved.slugs[card.dataset.url] = input.value; delete saved.confirmed[film.dataset.film]; persist(); };
    input.onchange = () => { paint(film); stats(); };
  });
  const btn = film.querySelector(".confirm");
  if (btn) btn.onclick = () => {
    if (Array.from(film.querySelectorAll(".card")).some(c => !slugOf(c).trim())) { alert("Every story needs an event."); return; }
    saved.confirmed[film.dataset.film] = true; persist(); paint(film); stats();
  };
});
document.getElementById("download").onclick = () => {
  if (films.some(f => !isDone(f))) return;
  const events = [];
  films.forEach(film => film.querySelectorAll(".card").forEach(card =>
    events.push({ url: card.dataset.url, film_id: film.dataset.film, event: slugOf(card).trim() })));
  const blob = new Blob([JSON.stringify({ window: CONFIG.window, events: events }, null, 2) + "\n"], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = "event_rulings.json"; a.click();
};
document.getElementById("reset").onclick = () => {
  if (confirm("Discard every edit on this page?")) { localStorage.removeItem(CONFIG.storeKey); location.reload(); }
};
stats();
</script>
</body>
</html>"""
)


if __name__ == "__main__":
    main()
