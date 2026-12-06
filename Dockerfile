FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
WORKDIR /app
COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade libssl3t64 openssl openssl-provider-legacy libzstd1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 tracegraph \
    && useradd --uid 10001 --gid tracegraph --no-create-home tracegraph \
    && mkdir /data && chown tracegraph:tracegraph /data
RUN install -d -m 0700 -o tracegraph -g tracegraph /backups
COPY app/ app/
COPY data/ data/
COPY deploy/railway-start.sh /app/railway-start.sh
ENV PYTHONDONTWRITEBYTECODE=1 TRACEGRAPH_DATA=/data
USER tracegraph
CMD ["python", "-m", "app", "api", "--host", "0.0.0.0"]
