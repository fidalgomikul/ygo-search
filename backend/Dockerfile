FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml ./
RUN mkdir -p src/ygosearch && touch src/ygosearch/__init__.py \
    && pip install . \
    && pip uninstall -y ygosearch

COPY src ./src
RUN pip install --no-deps .

RUN useradd --create-home app && mkdir -p /data && chown app /data
USER app
ENV DATA_DIR=/data

EXPOSE 8000
CMD ["sh", "-c", "ygo migrate && uvicorn ygosearch.api.main:app --host 0.0.0.0 --port 8000"]
