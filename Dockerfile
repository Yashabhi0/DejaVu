FROM python:3.11-slim

WORKDIR /code

# Note: this install is heavier now than the OpenAI-only version --
# torch + sentence-transformers pull in a larger set of dependencies,
# and the embedding model itself (~80MB) downloads on first run.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
