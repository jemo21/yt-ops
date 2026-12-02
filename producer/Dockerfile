FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core fonts-noto-extra \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY fonts/ fonts/
# Depth model for the parallax camera (Depth Anything V2 Small, Apache-2.0). If the download
# fails the build still succeeds and scenes fall back to the slow zoom.
RUN mkdir -p models && python -c "import urllib.request as u; u.urlretrieve('https://github.com/fabio-sim/Depth-Anything-ONNX/releases/download/v2.0.0/depth_anything_v2_vits.onnx', 'models/depth_anything_v2_vits.onnx')" \
    || echo "depth model not downloaded: parallax camera off"
COPY produce.py app.py thumbs.py brand.py parallax.py director.py ./
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
