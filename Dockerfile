FROM python:3.12-slim
WORKDIR /app
# The dataset is baked into the image (outside the data volume), so a Persistent Disk
# mounted at /app/data never hides it. The disk keeps only bot.db (progress).
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    DATASET_PATH=/app/dataset/cards.json \
    DB_PATH=/app/data/bot.db
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY data/cards.json ./dataset/cards.json
CMD ["python", "-m", "app"]
