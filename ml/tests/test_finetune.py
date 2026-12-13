"""Derived span labels for the fine-tuned tagger (NEU-3037, spec D-3031.8)."""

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
