# The pre-model ML environment (NEU-3037, NEU-3047). CPU-only torch. One lockfile, two targets:
#
# - `dev` (the `upmovies-ml` compose service): every dependency group, the spike's offline
#   commands included. The source is bind-mounted at /ml, so an edit needs no rebuild.
# - `prod` (the `backlotter-ml` Coolify resource, docker-compose.ml.yml): the service's
#   dependencies only, the source and the manifest copied in. The model files are not in the
#   image: they are read from the read-only volume at /models and checked against the manifest
#   at start (spec D-3047.3).
FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim AS base
ENV UV_PROJECT_ENVIRONMENT=/opt/ml-venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH=/opt/ml-venv/bin:$PATH \
    PYTHONPATH=/ml/src
WORKDIR /ml
COPY pyproject.toml uv.lock ./

FROM base AS dev
RUN uv sync --locked
WORKDIR /work

FROM base AS prod
RUN uv sync --locked --no-default-groups
COPY models.toml ./
COPY src ./src
# Offline: every file the tagger loads is on the volume, and a model that reached for the
# network would be one the manifest does not pin.
ENV ML_MANIFEST=/ml/models.toml \
    ML_MODELS_DIR=/models \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1
RUN useradd --system --uid 10001 --no-create-home ml
USER ml
EXPOSE 8000
CMD ["python", "-m", "ml_serve", "serve", "--host", "0.0.0.0", "--port", "8000"]
