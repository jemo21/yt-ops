FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core fonts-noto-extra \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY fonts/ fonts/
COPY produce.py app.py thumbs.py brand.py ./
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
