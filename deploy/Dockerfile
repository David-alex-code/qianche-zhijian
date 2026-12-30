# 在项目根目录构建：docker build -f deploy/Dockerfile -t qianche .
FROM python:3.12-slim
WORKDIR /srv
COPY deploy/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -r -u 10001 web && mkdir /data && chown web /data
COPY app ./app
COPY scripts ./scripts
COPY data/library.jsonl ./data/library.jsonl
ENV APP_PUBLIC=1 APP_LISTEN=0.0.0.0 PORT=8080 APP_DATA=/data CALL_LOG=/data/model_calls.jsonl PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2 MALLOC_MMAP_THRESHOLD_=1048576 MALLOC_TRIM_THRESHOLD_=1048576
USER web
VOLUME /data
EXPOSE 8080
CMD ["python", "-X", "utf8", "app/server.py"]
