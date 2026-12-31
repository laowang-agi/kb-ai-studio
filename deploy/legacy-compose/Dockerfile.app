ARG RUNTIME_IMAGE=kb-ai/runtime:latest
ARG OSSLSIGNCODE_VERSION=2.13
ARG OSSLSIGNCODE_COMMIT=97a9ade6ec71c4dd41e199079643465af3ee6096

FROM ${RUNTIME_IMAGE} AS osslsigncode-builder

ARG OSSLSIGNCODE_VERSION
ARG OSSLSIGNCODE_COMMIT

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        cmake \
        git \
        libcurl4-openssl-dev \
        libssl-dev \
        zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

RUN git init /tmp/osslsigncode \
    && git -C /tmp/osslsigncode remote add origin https://github.com/mtrojnar/osslsigncode.git \
    && git -C /tmp/osslsigncode fetch --depth 1 origin "${OSSLSIGNCODE_COMMIT}" \
    && git -C /tmp/osslsigncode checkout --detach FETCH_HEAD \
    && test "$(git -C /tmp/osslsigncode rev-parse HEAD)" = "${OSSLSIGNCODE_COMMIT}" \
    && cmake -S /tmp/osslsigncode -B /tmp/osslsigncode/build \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/opt/osslsigncode \
    && cmake --build /tmp/osslsigncode/build --parallel \
    && cmake --install /tmp/osslsigncode/build \
    && /opt/osslsigncode/bin/osslsigncode --version 2>&1 \
        | grep -E "osslsigncode[[:space:]]+${OSSLSIGNCODE_VERSION}([[:space:],]|$)"

FROM ${RUNTIME_IMAGE}

ENV PLAYWRIGHT_BROWSERS_PATH=/app/ms-playwright

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends osslsigncode \
    && rm -rf /var/lib/apt/lists/*

RUN python -m playwright install --with-deps chromium

COPY backend/models /app/backend/models
COPY backend/app /app/backend/app
COPY backend/routes /app/backend/routes
COPY backend/scripts /app/backend/scripts
COPY backend/__init__.py /app/backend/__init__.py
COPY backend/.env.example /app/backend/.env.example
COPY backend/config.example.json /app/backend/config.example.json
COPY backend/libs /app/backend/libs
COPY frontend-b/dist /app/frontend-b/dist
COPY CHANGELOG.md /app/CHANGELOG.md
COPY deploy/legacy-compose/entrypoint.release.sh /app/entrypoint.release.sh

RUN mkdir -p \
    /app/backend/data \
    /app/backend/logs \
    /app/backend/downloads \
    /app/backend/temp_audio \
    /app/backend/temp_gradio \
    /app/backend/temp_uploads \
    /app/backend/results \
    && sed -i 's/\r$//' /app/entrypoint.release.sh \
    && chmod +x /app/entrypoint.release.sh

ARG OSSLSIGNCODE_VERSION

COPY --from=osslsigncode-builder /opt/osslsigncode/bin/osslsigncode /usr/local/bin/osslsigncode

RUN osslsigncode --version 2>&1 \
    | grep -E "osslsigncode[[:space:]]+${OSSLSIGNCODE_VERSION}([[:space:],]|$)"

WORKDIR /app/backend

EXPOSE 8777

ENTRYPOINT ["/app/entrypoint.release.sh"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8777"]
