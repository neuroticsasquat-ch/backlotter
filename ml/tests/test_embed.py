"""The `embed` command's output (NEU-3045, spec D-3045.3), with a stub encoder."""

from spike_ml.embed import ENCODERS, dupe_text, embed_rows


def test_the_text_is_the_headline_a_space_and_the_dek():
    assert dupe_text({"title": "Bond Cast", "dek": "Pattinson is 007."}) == (
        "Bond Cast Pattinson is 007."
    )
    assert dupe_text({"title": "Bond Cast", "dek": None}) == "Bond Cast"


def test_every_row_gets_one_vector_by_url_in_order_across_batches():
    seen: list[list[str]] = []

    def stub(texts):
        seen.append(list(texts))
        return [[len(t), 0.1234567] for t in texts]

    rows = [{"url": f"u{i}", "title": f"T{i}", "dek": "d"} for i in range(5)]
    out = list(embed_rows(rows, stub, batch_size=2))

    assert [r["url"] for r in out] == ["u0", "u1", "u2", "u3", "u4"]
    assert out[0] == {"url": "u0", "vector": [4.0, 0.123457]}
    assert [len(b) for b in seen] == [2, 2, 1]
    assert seen[0] == ["T0 d", "T1 d"]


def test_both_encoders_named_by_the_spec_are_offered():
    assert ENCODERS == {
        "minilm": ("sentence-transformers/all-MiniLM-L6-v2", "mean"),
        "bge-small": ("BAAI/bge-small-en-v1.5", "cls"),
    }
