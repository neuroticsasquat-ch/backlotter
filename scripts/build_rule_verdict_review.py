"""Build the page for ruling on rule-verdict disagreements by hand (NEU-2948).

`scripts/measure_rule_verdicts.py` writes `disagreements.json`, every story where the rule
decided and the model answered otherwise, and `undecided_sample.json`, 100 stories the rule
left to the model. Each disagreement needs a human ruling before the hold-out can gate, and
each sampled story a yes or no (project spec `bl-rule-verdicts-project-spec.md` §4.5–4.6).
This turns the two files into one self-contained HTML page to give them on.

It reads no database and makes no network request. Run it in the container, on the
harness's `--out` directory:

    task shell
    python scripts/build_rule_verdict_review.py --in /tmp/rv --window <window> \
        --rule-commit <sha> > htmlcov/rule-verdict-review.html

Open the page from `file://` (`htmlcov/` is bind-mounted and gitignored). Rulings autosave to the browser's localStorage, so the page
can be closed and resumed, and download as `rulings.json` for
`measure_rule_verdicts.py --rulings`. The rows are rendered here, escaped, rather than by the
page's script: the story text comes from feeds, and the page only wires up the controls.
"""

import argparse
import html
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

Row = Mapping[str, Any]

STORE_KEY = "backlotter-rule-verdict-review-v1"


def _e(value: object) -> str:
    """`value` as text, escaped for an element body or a quoted attribute."""
    return html.escape("" if value is None else str(value), quote=True)


def _film_label(candidate: Row) -> str:
    year = candidate.get("year")
    return f"{candidate.get('title')} ({year})" if year else str(candidate.get("title"))


def _film_names(row: Row) -> dict[str, str]:
    """Each offered film's label by id, for naming the film a verdict points at."""
    return {str(c["film_id"]): _film_label(c) for c in row.get("candidates") or []}


def _named(film_id: str | None, names: Mapping[str, str]) -> str:
    if film_id is None:
        return ""
    return names.get(film_id) or f"film {film_id} (not among the replayed candidates)"


def _link(url: object) -> str:
    """The story's URL as a link, or as plain text when it is not http(s).

    A feed could carry a `javascript:` URL; rendered as an `href`, one click would run it."""
    text = "" if url is None else str(url)
    if urlparse(text).scheme in ("http", "https"):
        return f'<a class="src" href="{_e(text)}" target="_blank" rel="noopener">{_e(text)}</a>'
    return f'<span class="src">{_e(text)}</span>'


def _evidence(evidence: Mapping[str, Any] | None) -> str:
    if not evidence:
        return ""
    parts = [
        f"{_e(key)}: <q>{_e(value if isinstance(value, str) else json.dumps(value))}</q>"
        for key, value in evidence.items()
    ]
    return f'<span class="evidence">{" · ".join(parts)}</span>'


def _story(row: Row, number: int) -> str:
    """What every card shows of the story: where it came from, its text and its candidates."""
    fetched = str(row.get("fetched_at") or "")[:10]
    candidates = row.get("candidates") or []
    cand_rows = "".join(
        "<tr>"
        f"<td>{_e(_film_label(c))}</td>"
        f"<td>{_e(c.get('director') or '—')}</td>"
        f"<td>{_e(', '.join(c.get('cast') or []) or '—')}</td>"
        "</tr>"
        for c in candidates
    )
    table = (
        '<table class="cands"><thead><tr><th>candidate</th><th>director</th><th>cast</th>'
        f"</tr></thead><tbody>{cand_rows}</tbody></table>"
        if candidates
        else '<p class="muted">No candidates offered.</p>'
    )
    return (
        f'<div class="top">#{number} · {_e(row.get("source"))} · {_e(fetched)}</div>'
        f'<h3 class="headline">{_e(row.get("headline"))}</h3>'
        f'<p class="dek">{_e(row.get("dek"))}</p>'
        f"{_link(row.get('url'))}"
        f"{table}"
    )


def _verdicts(row: Row, names: Mapping[str, str]) -> str:
    rule = row.get("rule") or {}
    model = row.get("model") or {}
    rule_film = _named(rule.get("film_id"), names)
    model_film = _named(model.get("film_id"), names)
    confidence = model.get("confidence")
    shown = f"{confidence:.2f}" if isinstance(confidence, int | float) else "—"
    return (
        '<div class="verdicts">'
        f'<div class="v"><b>Rule</b> {_e(rule.get("outcome"))}'
        f"{' → ' + _e(rule_film) if rule_film else ''} · <code>{_e(rule.get('rule'))}</code>"
        f" {_evidence(rule.get('evidence'))}</div>"
        f'<div class="v"><b>Model</b> {_e(model.get("outcome"))}'
        f"{' → ' + _e(model_film) if model_film else ''}"
        f" · note <code>{_e(model.get('note') or '—')}</code> · confidence {_e(shown)}</div>"
        "</div>"
    )


def _disagreement(row: Row, number: int) -> str:
    story_id = str(row["story_id"])
    names = _film_names(row)
    rule = row.get("rule") or {}
    model = row.get("model") or {}
    # The model chose from the candidates of its day, which the replay may no longer offer;
    # its film stays a ruling the user can give (spec §4.3, "adjudication absorbs the
    # difference").
    films = list(names)
    model_film = model.get("film_id")
    if model_film and model_film not in names:
        films.append(model_film)
    name = f"truth-{story_id}"
    truths = [
        f'<label><input type="radio" name="{_e(name)}" value="reject"> reject</label>',
        *(
            f'<label><input type="radio" name="{_e(name)}" value="link:{_e(film_id)}"> '
            f"link → {_e(_named(film_id, names))}</label>"
            for film_id in films
        ),
    ]
    identities = "".join(
        f'<option value="{_e(film_id)}">{_e(_named(film_id, names))}</option>' for film_id in films
    )
    return (
        f'<article class="card" data-kind="ruling" data-story-id="{_e(story_id)}"'
        f' data-rule-outcome="{_e(rule.get("outcome"))}"'
        f' data-rule-film="{_e(rule.get("film_id") or "")}"'
        f' data-model-outcome="{_e(model.get("outcome"))}"'
        f' data-model-film="{_e(model_film or "")}">'
        f"{_story(row, number)}"
        f"{_verdicts(row, names)}"
        '<div class="controls">'
        f'<div class="truth"><span class="lbl">truth</span>{"".join(truths)}</div>'
        '<div class="row">'
        '<label class="identity-wrap">identity (a rejection about a candidate) '
        '<select class="identity"><option value="">— about none of them —</option>'
        f"{identities}</select></label>"
        '<button type="button" data-take="rule">rule is right</button>'
        '<button type="button" data-take="model">model is right</button>'
        "</div>"
        '<input class="note" placeholder="note (optional)" autocomplete="off">'
        "</div>"
        "</article>"
    )


def _undecided(row: Row, number: int) -> str:
    story_id = str(row["story_id"])
    name = f"spans-{story_id}"
    return (
        f'<article class="card" data-kind="undecided" data-story-id="{_e(story_id)}">'
        f"{_story(row, number)}"
        f"{_verdicts(row, _film_names(row))}"
        '<div class="controls"><div class="truth">'
        '<span class="lbl">decidable with person and organisation spans the catalog does not '
        "hold?</span>"
        f'<label><input type="radio" name="{_e(name)}" value="yes"> yes</label>'
        f'<label><input type="radio" name="{_e(name)}" value="no"> no</label>'
        "</div>"
        '<input class="note" placeholder="note (optional)" autocomplete="off">'
        "</div>"
        "</article>"
    )


def build_page(
    disagreements: Sequence[Row],
    undecided: Sequence[Row],
    *,
    window: str | None = None,
    rule_commit: str | None = None,
) -> str:
    """The review page for one harness run. Pure."""
    config = json.dumps(
        {"storeKey": STORE_KEY, "window": window, "ruleCommit": rule_commit}
    ).replace("</", "<\\/")
    body = (
        f'<h2 id="disagreements">Disagreements ({len(disagreements)})</h2>'
        "<p class=\"muted\">The rule decided and the model answered otherwise. Rule on what the "
        "story's verdict should have been: a link to one film, or a rejection. When the truth "
        "is a rejection but the story is about a candidate, say which (spec §4.5).</p>"
        + "".join(_disagreement(r, n) for n, r in enumerate(disagreements, 1))
        + f'<h2 id="undecided">Undecided sample ({len(undecided)})</h2>'
        "<p class=\"muted\">Stories the rule left to the model. Would each become decidable if "
        "the rule also had the person and organisation names in its text that the catalog "
        "does not hold? The NER milestone opens at 25 yeses or more (spec §4.6).</p>"
        + "".join(_undecided(r, n) for n, r in enumerate(undecided, 1))
    )
    return _TEMPLATE.replace("/*__CONFIG__*/null", config).replace("<!--__BODY__-->", body)


def _read(directory: Path, name: str) -> list[Row]:
    path = directory / name
    if not path.exists():
        raise SystemExit(f"{path} not found: run scripts/measure_rule_verdicts.py --out first")
    return json.loads(path.read_text())


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--in",
        dest="in_dir",
        type=Path,
        required=True,
        help="the harness's --out directory, holding disagreements.json and undecided_sample.json",
    )
    parser.add_argument(
        "--window", default=None, help="the window the rulings cover, written to rulings.json"
    )
    parser.add_argument(
        "--rule-commit", default=None, help="the commit that froze the rule, for rulings.json"
    )
    args = parser.parse_args(argv)
    disagreements = _read(args.in_dir, "disagreements.json")
    undecided = _read(args.in_dir, "undecided_sample.json")
    page = build_page(
        disagreements, undecided, window=args.window, rule_commit=args.rule_commit
    )
    sys.stdout.buffer.write(page.encode("utf-8"))
    sys.stdout.buffer.flush()
    print(
        f"{len(disagreements)} disagreements, {len(undecided)} undecided stories",
        file=sys.stderr,
    )


_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rule-verdict review</title>
<style>
  :root { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { margin: 0; background: #f4f5f7; color: #1a1a1a; }
  header { position: sticky; top: 0; background: #fff; border-bottom: 1px solid #ddd;
    padding: 10px 16px; display: flex; gap: 12px; align-items: center; flex-wrap: wrap; z-index: 10; }
  header .stats { font-size: 13px; color: #444; }
  header .grow { flex: 1; }
  header input.meta { padding: 4px 8px; border: 1px solid #bbb; border-radius: 6px; width: 150px; }
  button, select, input { font-size: 14px; }
  button { padding: 5px 10px; border: 1px solid #bbb; border-radius: 6px; background: #fff; cursor: pointer; }
  button.primary { background: #1f6feb; color: #fff; border-color: #1f6feb; font-weight: 600; }
  main { padding: 16px; max-width: 980px; margin: 0 auto; display: flex; flex-direction: column; gap: 10px; }
  h2 { margin: 18px 0 0; }
  .muted { color: #666; font-size: 13px; margin: 0; }
  .card { background: #fff; border: 1px solid #e0e0e0; border-left: 4px solid #f59e0b;
    border-radius: 8px; padding: 12px 14px; }
  .card.done { border-left-color: #16a34a; }
  .hide-done .card.done { display: none; }
  .top { font-size: 12px; color: #666; }
  .headline { margin: 2px 0 4px; font-size: 15px; line-height: 1.35; }
  .dek { font-size: 13px; color: #333; line-height: 1.45; margin: 0 0 6px; }
  .src { color: #1f6feb; font-size: 12px; word-break: break-all; }
  table.cands { border-collapse: collapse; margin: 8px 0; font-size: 12px; width: 100%; }
  table.cands th, table.cands td { text-align: left; padding: 3px 6px; border-bottom: 1px solid #eee;
    vertical-align: top; }
  table.cands th { color: #666; font-weight: 600; }
  .verdicts { font-size: 13px; display: flex; flex-direction: column; gap: 3px; margin: 6px 0; }
  .evidence { color: #555; font-size: 12px; }
  .controls { border-top: 1px dashed #ddd; padding-top: 8px; display: flex; flex-direction: column; gap: 6px; }
  .truth { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; font-size: 13px; }
  .lbl { font-weight: 600; font-size: 12px; color: #444; }
  .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 12px; }
  .identity-wrap.off { opacity: 0.4; }
  .note { padding: 4px 8px; border: 1px solid #ccc; border-radius: 6px; }
  .saved { font-size: 12px; color: #16a34a; }
</style>
</head>
<body>
<header>
  <strong>Rule-verdict review</strong>
  <label>window <input class="meta" id="window" autocomplete="off"></label>
  <label>rule commit <input class="meta" id="rule-commit" autocomplete="off"></label>
  <label><input type="checkbox" id="hide-done"> hide finished</label>
  <span class="grow"></span>
  <span class="stats" id="stats"></span>
  <span class="saved" id="saved"></span>
  <button id="reset">Reset</button>
  <button class="primary" id="download">Download rulings.json</button>
</header>
<main id="main">
<!--__BODY__-->
</main>
<script>
const CONFIG = /*__CONFIG__*/null;
let saved = {};
try { saved = JSON.parse(localStorage.getItem(CONFIG.storeKey) || "{}"); } catch (e) {}
const state = {
  // The flags the page was built with win over a saved value: a page rebuilt for a new
  // window or a newly frozen rule must not download the old one's.
  window: CONFIG.window || (saved.meta && saved.meta.window) || "",
  rule_commit: CONFIG.ruleCommit || (saved.meta && saved.meta.rule_commit) || "",
  rulings: saved.rulings || {},
  undecided: saved.undecided || {},
};
const cards = Array.from(document.querySelectorAll("article.card"));

function persist() {
  const el = document.getElementById("saved");
  try {
    localStorage.setItem(CONFIG.storeKey, JSON.stringify({
      meta: { window: state.window, rule_commit: state.rule_commit },
      rulings: state.rulings, undecided: state.undecided,
    }));
  } catch (e) {
    // Storage can be off (a private window, a data: URL). Say so rather than lose rulings
    // silently: they still download.
    el.style.color = "#dc2626";
    el.textContent = "not saved: browser storage is unavailable, download before closing";
    return;
  }
  el.textContent = "saved ✓";
  clearTimeout(persist.t); persist.t = setTimeout(() => el.textContent = "", 1200);
}

function checked(card) {
  const r = card.querySelector(".truth input:checked");
  return r ? r.value : "";
}

// Read one card's controls into the state.
function read(card) {
  const id = card.dataset.storyId;
  const note = card.querySelector(".note").value;
  const value = checked(card);
  if (card.dataset.kind === "ruling") {
    const identity = card.querySelector(".identity").value;
    state.rulings[id] = {
      truth: value === "reject" ? "reject" : value ? "link" : "",
      film_id: value.startsWith("link:") ? value.slice(5) : null,
      identity_film_id: identity || null,
      note: note,
    };
  } else {
    state.undecided[id] = { answer: value, note: note };
  }
}

// Show one card's state in its controls.
function show(card) {
  const id = card.dataset.storyId;
  if (card.dataset.kind === "ruling") {
    const s = state.rulings[id] || {};
    const value = s.truth === "reject" ? "reject" : s.truth === "link" ? "link:" + s.film_id : "";
    card.querySelectorAll(".truth input").forEach(r => r.checked = r.value === value);
    const identity = card.querySelector(".identity");
    identity.value = s.identity_film_id || "";
    identity.disabled = s.truth !== "reject";
    card.querySelector(".identity-wrap").classList.toggle("off", s.truth !== "reject");
    card.querySelector(".note").value = s.note || "";
    card.classList.toggle("done", !!s.truth);
  } else {
    const s = state.undecided[id] || {};
    card.querySelectorAll(".truth input").forEach(r => r.checked = r.value === s.answer);
    card.querySelector(".note").value = s.note || "";
    card.classList.toggle("done", !!s.answer);
  }
}

function stats() {
  const ruled = cards.filter(c => c.dataset.kind === "ruling");
  const sample = cards.filter(c => c.dataset.kind === "undecided");
  const doneRuled = ruled.filter(c => c.classList.contains("done")).length;
  const doneSample = sample.filter(c => c.classList.contains("done")).length;
  const yes = sample.filter(c => (state.undecided[c.dataset.storyId] || {}).answer === "yes").length;
  document.getElementById("stats").textContent =
    `ruled ${doneRuled}/${ruled.length} · undecided answered ${doneSample}/${sample.length} (${yes} yes)`;
}

// "rule is right" / "model is right": take that side's verdict as the truth.
function take(card, side) {
  const outcome = card.dataset[side + "Outcome"];
  const film = card.dataset[side + "Film"];
  if (outcome === "link" && !film) return;  // a link names a film, or it is no ruling
  const id = card.dataset.storyId;
  const s = state.rulings[id] || { identity_film_id: null, note: "" };
  s.truth = outcome === "link" ? "link" : "reject";
  s.film_id = outcome === "link" ? film : null;
  state.rulings[id] = s;
}

cards.forEach(card => {
  show(card);
  const changed = () => { read(card); show(card); stats(); persist(); };
  card.querySelectorAll(".truth input").forEach(r => r.onchange = changed);
  card.querySelector(".note").oninput = () => { read(card); persist(); };
  const identity = card.querySelector(".identity");
  if (identity) identity.onchange = changed;
  card.querySelectorAll("button[data-take]").forEach(b => b.onclick = () => {
    take(card, b.dataset.take); show(card); stats(); persist();
  });
});

const windowInput = document.getElementById("window");
const commitInput = document.getElementById("rule-commit");
windowInput.value = state.window;
commitInput.value = state.rule_commit;
windowInput.oninput = e => { state.window = e.target.value; persist(); };
commitInput.oninput = e => { state.rule_commit = e.target.value; persist(); };
document.getElementById("hide-done").onchange = e =>
  document.getElementById("main").classList.toggle("hide-done", e.target.checked);

// rulings.json, in the M1 shared contract's shape: only what has been ruled on.
function buildRulings() {
  const rulings = [];
  const sample = [];
  cards.forEach(card => {
    const id = card.dataset.storyId;
    if (card.dataset.kind === "ruling") {
      const s = state.rulings[id];
      if (!s || !s.truth) return;
      rulings.push({
        story_id: id,
        truth: s.truth,
        film_id: s.truth === "link" ? s.film_id : null,
        identity_film_id: s.truth === "reject" ? (s.identity_film_id || null) : null,
        note: s.note || null,
      });
    } else {
      const s = state.undecided[id];
      if (!s || !s.answer) return;
      sample.push({ story_id: id, decidable_with_spans: s.answer === "yes", note: s.note || null });
    }
  });
  return {
    window: state.window || null,
    rule_commit: state.rule_commit || null,
    rulings: rulings,
    undecided_sample: sample,
  };
}

document.getElementById("download").onclick = () => {
  const out = buildRulings();
  const missing = cards.filter(c => !c.classList.contains("done")).length;
  if (missing && !confirm(`${missing} stories have no answer yet and will be left out. Download anyway?`)) return;
  const blob = new Blob([JSON.stringify(out, null, 2) + "\n"], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = "rulings.json"; a.click();
};
document.getElementById("reset").onclick = () => {
  if (confirm("Discard every ruling on this page?")) { localStorage.removeItem(CONFIG.storeKey); location.reload(); }
};
stats();
</script>
</body>
</html>"""


if __name__ == "__main__":
    main()
