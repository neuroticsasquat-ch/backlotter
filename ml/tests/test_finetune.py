"""Derived span labels for the fine-tuned tagger (NEU-3037, spec D-3031.8)."""

from pathlib import Path

from spike_ml.finetune import find_spans, words


def test_a_title_is_found_on_word_boundaries_and_the_outer_mention_kept():
    text = "Dune: Part Three trailer; Upgrade is not Up"
    spans = find_spans(text, ["Dune", "dune: part three", "Up"])
    tokens = [w for w, _, _ in words(text)]
    assert [" ".join(tokens[a : b + 1]) for a, b in spans] == ["Dune : Part Three", "Up"]


def test_a_linked_story_naming_its_film_becomes_an_example_and_one_not_naming_it_does_not():
    from spike_ml.finetune import history_examples

    rows = [
        {"title": "Dune: Part Three wraps", "dek": "", "titles": ["Dune: Part Three"]},
        {"title": "Villeneuve's next wraps", "dek": "", "titles": ["Dune: Part Three"]},
    ]
    (example,) = history_examples(rows)
    assert example["ner"] == [[0, 3, "film title"]]


def test_a_swapped_copy_puts_another_title_where_the_title_was():
    from spike_ml.finetune import swapped

    ex = {"tokenized_text": ["Dune", "wraps", "filming"], "ner": [[0, 0, "film title"]]}
    (copy,) = swapped([ex], ["The Long Walk"], copies=1)
    assert copy["tokenized_text"] == ["The", "Long", "Walk", "wraps", "filming"]
    assert copy["ner"] == [[0, 2, "film title"]]


def test_a_swap_never_draws_a_labelled_film_or_a_placeholder():
    from spike_ml.finetune import swap_titles

    catalog = [
        {"film_id": "a", "tmdb_id": 1, "title": "Dune"},
        {"film_id": "b", "tmdb_id": 2, "title": "Untitled Bond Film"},
        {"film_id": "c", "tmdb_id": 3, "title": "Weapons"},
    ]
    assert swap_titles(catalog, [1, None]) == ["Weapons"]


def test_the_archive_keeps_stories_naming_a_title_and_as_many_without():
    from spike_ml.finetune import archive_examples

    rows = [
        {"url": "a", "title": "Dune wraps", "dek": ""},
        {"url": "b", "title": "Box office slows", "dek": ""},
        {"url": "c", "title": "Studio earnings", "dek": ""},
        {"url": "d", "title": "A sequel is coming", "dek": ""},
        {"url": "e", "title": "Not labelled", "dek": ""},
    ]
    haiku = {"a": ["Dune"], "b": [], "c": [], "d": ["Weapons 2"]}
    data, counts = archive_examples(rows, haiku)
    assert sorted(len(ex["ner"]) for ex in data) == [0, 1]
    assert counts == {
        "labelled": 4,
        "with_span": 1,
        "without_span_drawn": 1,
        "without_span_available": 2,
        "haiku_title_not_in_text": 1,
    }


def test_word_tags_mark_a_title_begin_and_inside():
    from spike_ml.finetune import word_tags

    ex = {"tokenized_text": ["the", "Long", "Walk", "trailer"], "ner": [[1, 2, "film title"]]}
    assert word_tags(ex) == [0, 1, 2, 0]


def test_bio_tags_become_character_spans_and_a_stray_inside_opens_one():
    from spike_ml.tag import bio_spans

    text = "The Long Walk and Weapons trailers"
    ws = words(text)
    tags = ["B-TITLE", "I-TITLE", "I-TITLE", "O", "I-TITLE", "O"]
    assert [text[a:b] for a, b in bio_spans(ws, tags)] == ["The Long Walk", "Weapons"]


def test_word_by_word_entities_one_space_apart_merge_into_one():
    from spike_ml.tag import merge_adjacent

    text = "The Long Walk and Weapons"
    entities = [
        {"start": 4, "end": 8, "text": "Long"},
        {"start": 0, "end": 3, "text": "The"},
        {"start": 9, "end": 13, "text": "Walk"},
        {"start": 18, "end": 25, "text": "Weapons"},
    ]
    assert [e["text"] for e in merge_adjacent(text, entities)] == ["The Long Walk", "Weapons"]


def test_a_gliner_fine_tune_leaves_only_its_final_model(monkeypatch, tmp_path):
    import gliner

    from spike_ml.finetune import train_gliner

    seen = {}

    class Fake:
        def train_model(self, *, output_dir, **kwargs):
            seen.update(kwargs)
            (Path(output_dir) / "checkpoint-1").mkdir(parents=True)

        def save_pretrained(self, path):
            Path(path).mkdir()
            (Path(path) / "pytorch_model.bin").write_bytes(b"")

    monkeypatch.setattr(gliner.GLiNER, "from_pretrained", lambda base: Fake())
    example = {"tokenized_text": ["Dune"], "ner": [[0, 0, "film title"]]}
    train_gliner("base", [example], tmp_path / "news-ft", epochs=1, device="cpu")
    assert seen["save_strategy"] == "no"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["news-ft"]
