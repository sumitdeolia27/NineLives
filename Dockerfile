# The autopilot.
FROM python:3.13-slim
# Nothing here uses pip, and the libraries inside it have known holes.
RUN pip uninstall --yes --root-user-action ignore pip
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-cache --no-default-groups --no-install-project
COPY src ./src
RUN uv sync --locked --no-cache --no-default-groups --no-editable
USER 10001
CMD [".venv/bin/python", "-m", "ninelives.autopilot"]
