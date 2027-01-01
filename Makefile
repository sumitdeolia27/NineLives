.PHONY: check up demo down baseline spike aws-up aws-status aws-down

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

# The lab on real AWS. It costs money until 'make aws-down'.
# Needs Terraform, the AWS CLI signed in with 'aws login', kubectl, Helm and Docker.
aws-up:
	bash scripts/aws-up.sh

# Everything of the lab that exists on AWS. Prints nothing if nothing is left.
aws-status:
	@bash scripts/aws-status.sh

aws-down:
	bash scripts/aws-down.sh
