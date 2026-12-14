# The spike's ML environment (NEU-3037). Dependencies only: the source is bind-mounted at /ml
# by the `ml` compose service, so an edit needs no rebuild. CPU-only torch.
FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim
ENV UV_PROJECT_ENVIRONMENT=/opt/ml-venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH=/opt/ml-venv/bin:$PATH \
    PYTHONPATH=/ml/src
WORKDIR /ml
COPY pyproject.toml uv.lock ./
RUN uv sync --locked
WORKDIR /work
