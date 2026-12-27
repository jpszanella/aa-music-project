# The web app with the neural drum separator, for a small private server.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
RUN pip install --no-cache-dir uv==0.11.32 \
    && useradd --create-home app

COPY pipeline/pyproject.toml pipeline/uv.lock pipeline/README.md ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache

# Processor-only torch: the one in uv.lock brings gigabytes of graphics card libraries.
RUN uv pip install --no-cache --index-url https://download.pytorch.org/whl/cpu torch==2.15.0 \
    && uv pip install --no-cache demucs==4.1.0

# Keep the separator's weights in the image, so that no song waits for a download.
ENV TORCH_HOME=/opt/torch HF_HUB_OFFLINE=1
RUN .venv/bin/python -c "from demucs.pretrained import get_model; get_model('htdemucs')"

COPY pipeline/src ./src
RUN uv sync --frozen --no-dev --no-editable --inexact --no-cache

COPY deploy/start.sh /start.sh
# Machines often show more cores than the service may use.
ENV PATH=/app/.venv/bin:$PATH NUMBA_CACHE_DIR=/tmp/numba OMP_NUM_THREADS=8 PORT=8000
CMD ["sh", "/start.sh"]
