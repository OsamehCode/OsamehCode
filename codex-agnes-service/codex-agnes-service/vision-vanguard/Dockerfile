FROM ghcr.io/open-webui/open-webui:main
# Complete de-brand: override the build-time default brand name in the built frontend assets.
USER root
# NOTE: PLAYWRIGHT_BROWSERS_PATH must be set BEFORE `playwright install` so the
# browser binaries land where the runtime looks for them.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    VV_WORKDIR=/app/backend/data/vv
RUN \
  cd /app/build && \
  # index.html title/meta
  sed -i 's/Open WebUI/Vision Vanguard/g' index.html && \
  # client bundle (UI strings, OAuth name, config fallbacks)
  for f in _app/immutable/chunks/*.js _app/immutable/nodes/*.js; do \
    sed -i 's/Open WebUI/Vision Vanguard/g' "$f"; \
  done && \
  # backend: stop appending " (Open WebUI)" to the configured name
  sed -i "s/WEBUI_NAME += ' (Open WebUI)'/pass/" /app/backend/open_webui/env.py && \
  # agent toolkit deps (git + docker CLI + PowerShell 7 + Kaggle API + ML stack + web/browser automation)
  apt-get update && apt-get install -y --no-install-recommends git docker.io wget && rm -rf /var/lib/apt/lists/* && \
  # PowerShell 7 (pwsh) — real PowerShell for the run_powershell tool
  wget -q https://github.com/PowerShell/PowerShell/releases/download/v7.4.6/powershell-7.4.6-linux-x64.tar.gz -O /tmp/pwsh.tgz && \
  mkdir -p /opt/microsoft/powershell/7 && tar -xzf /tmp/pwsh.tgz -C /opt/microsoft/powershell/7 && \
  chmod +x /opt/microsoft/powershell/7/pwsh && ln -s /opt/microsoft/powershell/7/pwsh /usr/bin/pwsh && rm /tmp/pwsh.tgz && \
  pip install --no-cache-dir kaggle pandas numpy scikit-learn requests httpx playwright flask && \
  # Chromium for the browser-control tools (with system deps)
  playwright install --with-deps chromium && \
  # agent workspace
  mkdir -p /app/backend/data/vv/downloads /app/backend/data/vv/screenshots /app/backend/data/uploads

USER 0:0
ENV WEBUI_NAME="Vision Vanguard" \
    DEFAULT_MODELS=laguna-s-2.1 \
    ENABLE_OLLAMA_API=false \
    ENABLE_LOGIN_FORM=true \
    ENABLE_SIGNUP=true

# artifact download server (serves /app/backend/data/vv on :8081, read-only, token-gated)
COPY download_server.py /app/backend/download_server.py
