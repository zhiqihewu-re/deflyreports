ARG FRONTEND_STAGE=frontend-source
ARG RUNTIME_STAGE=runtime-source
FROM public.ecr.aws/docker/library/node:22-bookworm-slim AS frontend-source
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM scratch AS frontend-local
COPY --from=built_frontend / /build/dist/

FROM ${FRONTEND_STAGE} AS frontend

FROM public.ecr.aws/docker/library/python:3.11-slim AS runtime-source
WORKDIR /opt/hj
RUN apt-get update && apt-get install -y --no-install-recommends \
    fontconfig libpango-1.0-0 libpangoft2-1.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock && pip check

FROM defly-v61:r24-deps AS runtime-local

FROM ${RUNTIME_STAGE} AS app
WORKDIR /opt/hj
COPY assets/print/ /opt/print/
COPY backend/ backend/
COPY runtime.py worker.py ./
COPY --from=frontend /build/dist/ frontend/dist/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
