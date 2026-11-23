FROM python:3.12-slim-bookworm

WORKDIR /app
COPY requirements/ requirements/
RUN python -m pip install --no-cache-dir --require-hashes -r requirements/research.txt

COPY pyproject.toml README.md LICENSE MANIFEST.in ./
COPY src/ src/
RUN python -m pip install --no-cache-dir --no-deps --no-build-isolation . \
    && useradd --create-home --uid 10001 quant \
    && install -d -m 0700 -o quant -g quant /data

ENV HOST=0.0.0.0 PORT=8000 QUANT_RESEARCH_DB=/data/research.sqlite3
USER quant
EXPOSE 8000
CMD ["quant-brain"]
