FROM python:3.13-slim
# Nothing here uses pip, and the libraries inside it have known holes.
RUN pip uninstall --yes --root-user-action ignore pip
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-cache --only-group app
COPY app ./app
USER 10001
EXPOSE 8000
# On SIGTERM uvicorn finishes open requests, then exits. It keeps idle connections longer than
# Traefik does (90 seconds), so Traefik never reuses one that the app has just closed.
CMD [".venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--timeout-keep-alive", "120", "--timeout-graceful-shutdown", "10", "--no-access-log"]
