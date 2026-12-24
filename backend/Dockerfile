FROM python:3.13-slim
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 PATH="/srv/.venv/bin:$PATH" PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY app app
COPY agents agents
COPY migrations migrations
RUN useradd --system pharmaflow
USER pharmaflow
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
