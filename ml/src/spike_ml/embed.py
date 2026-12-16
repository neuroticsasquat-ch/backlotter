"""Sentence embeddings for the near-duplicate measures (NEU-3045, spec D-3045.3).

Each story is read as its headline, a space and its dek, and embedded by a small sentence
encoder on CPU, pooled as its model card says, and normalised to unit length. The harness
(`scripts/spike_dupes.py`) takes the cosine of two vectors itself, so no script imports an ML
library. Nothing is fine-tuned.
"""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any

# name: (Hugging Face id, pooling). all-MiniLM-L6-v2's card mean-pools the token embeddings
# under the attention mask; bge-small-en-v1.5's takes the [CLS] token. Both then normalise.
ENCODERS: dict[str, tuple[str, str]] = {
    "minilm": ("sentence-transformers/all-MiniLM-L6-v2", "mean"),
    "bge-small": ("BAAI/bge-small-en-v1.5", "cls"),
}

Encode = Callable[[Sequence[str]], Sequence[Sequence[float]]]


def dupe_text(row: Mapping[str, Any]) -> str:
    """The headline, a space and the dek (D-3045.3). `scripts/spike_dupes.py` reads the same
    text for its Jaccard measure."""
    dek = row.get("dek") or ""
    return f"{row['title']} {dek}" if dek else row["title"]


def embed_rows(
    rows: Iterable[Mapping[str, Any]], encode: Encode, batch_size: int = 64
) -> Iterator[dict[str, Any]]:
    """`{"url", "vector"}` for every row, in order, the vector rounded to 6 places."""
    batch: list[Mapping[str, Any]] = []

    def flush() -> Iterator[dict[str, Any]]:
        vectors = encode([dupe_text(r) for r in batch])
        for row, vector in zip(batch, vectors, strict=True):
            yield {"url": row["url"], "vector": [round(float(x), 6) for x in vector]}
        batch.clear()

    for row in rows:
        batch.append(row)
        if len(batch) == batch_size:
            yield from flush()
    if batch:
        yield from flush()


def hf_encoder(name: str, device: str = "cpu") -> Encode:
    """An encoder from `ENCODERS`, loaded through `transformers` (already in the lockfile
    through GLiNER)."""
    import torch
    from transformers import AutoModel, AutoTokenizer

    model_id, pooling = ENCODERS[name]
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    model = AutoModel.from_pretrained(model_id).to(device).eval()

    def encode(texts: Sequence[str]) -> list[list[float]]:
        batch = tokenizer(
            list(texts), padding=True, truncation=True, max_length=256, return_tensors="pt"
        ).to(device)
        with torch.no_grad():
            tokens = model(**batch).last_hidden_state
        if pooling == "cls":
            pooled = tokens[:, 0]
        else:
            mask = batch["attention_mask"].unsqueeze(-1).to(tokens.dtype)
            pooled = (tokens * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
        return torch.nn.functional.normalize(pooled, p=2, dim=1).tolist()

    return encode
