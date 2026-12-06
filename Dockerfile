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
ADD --checksum=sha256:b2a89173391ca774c2d7323090a993a9a1553faa5b40eb37bb7cec6685fbea47 https://huggingface.co/minishlab/potion-base-2M/resolve/389b9f64be5aa4ae7a6bc6fe95ef20ce485ae5da/config.json /opt/potion/config.json
ADD --checksum=sha256:e67e803f624fb4d67dea1c730d06e1067e1b14d830e2c2202569e3ef0f70bb50 https://huggingface.co/minishlab/potion-base-2M/resolve/389b9f64be5aa4ae7a6bc6fe95ef20ce485ae5da/tokenizer.json /opt/potion/tokenizer.json
ADD --checksum=sha256:f95ffde02ad06f63ae38eb9d400038cd5ccaf8411ec3cb650c6025113f96cbb8 https://huggingface.co/minishlab/potion-base-2M/resolve/389b9f64be5aa4ae7a6bc6fe95ef20ce485ae5da/model.safetensors /opt/potion/model.safetensors
COPY deploy/LICENSE-potion /opt/potion/LICENSE
RUN chmod 0444 /opt/potion/*
ENV PYTHONDONTWRITEBYTECODE=1 TRACEGRAPH_DATA=/data TRACEGRAPH_EMBEDDER_DIR=/opt/potion OPENBLAS_NUM_THREADS=1 RAYON_NUM_THREADS=1
USER tracegraph
CMD ["python", "-m", "app", "api", "--host", "0.0.0.0"]
