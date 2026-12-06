# 4차: 클라우드 배포용 이미지 (리눅스). 빌드: docker build -f deploy/Dockerfile -t g2b-radar .
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      poppler-utils libreoffice-writer libreoffice-calc libreoffice-impress \
      tesseract-ocr tesseract-ocr-kor fonts-nanum git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY collector/requirements.txt collector/requirements.txt
RUN pip install --no-cache-dir -r collector/requirements.txt \
    && pip install --no-cache-dir "rfplens @ git+https://github.com/lemonbuilder/demand_to_deal.git#subdirectory=rfplens"
COPY collector collector
COPY extension extension
COPY config.toml sites.toml ./
COPY deploy/config.cloud.toml deploy/config.cloud.toml
ENV PYTHONPATH=/app/collector RADAR_DATA=/data RADAR_CONFIG=/app/deploy/config.cloud.toml RFPLENS_OCR=tesseract
VOLUME /data
EXPOSE 8765
CMD ["python", "-m", "radar", "serve"]
