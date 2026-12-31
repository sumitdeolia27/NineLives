.PHONY: check up demo down baseline spike

# Format, lint, types and tests. Needs no cluster.
check:
	uv run --locked ruff format --check .
	uv run --locked ruff check .
	uv run --locked mypy
	uv run --locked pytest

# Create the local cluster and start the app, the fake cloud and the autopilot.
# Needs Docker, k3d, kubectl, Helm and uv.
up:
	bash scripts/up.sh

# Start traffic and open the dashboard. Needs a running cluster, k6 and Node.
demo:
	bash scripts/demo.sh --open

# Measure what one kill costs without the autopilot. Needs a fresh 'make up' and k6.
baseline:
	bash scripts/baseline.sh

# Stop the fake cloud first, or it would replace the servers being deleted.
down:
	uv run --locked python -m ninelives.fakecloud stop
	k3d cluster delete ninelives

# Prove that a killed k3d node can be replaced. Needs Docker, k3d and kubectl.
spike:
	bash scripts/spike.sh
