FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir uv==0.13.13
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable
ENV PATH="/app/.venv/bin:$PATH"
RUN mkdir /app/data && chown 10001:10001 /app/data
USER 10001:10001
CMD ["python", "-m", "tojo.collector"]
