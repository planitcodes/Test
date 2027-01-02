# The tag must match the playwright version in requirements.lock.
FROM mcr.microsoft.com/playwright/python:v1.63.0-noble
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 DISPLAY=:99 PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv x11vnc websockify openbox && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/venv && mkdir -p -m 1777 /tmp/.X11-unix
WORKDIR /app
COPY backend/requirements.lock .
RUN /opt/venv/bin/pip install --no-deps -r requirements.lock
COPY backend/apply_app ./apply_app
COPY docker/browser.sh /browser.sh
USER 1000:1000
CMD ["bash", "/browser.sh"]
