#!/usr/bin/env bash
# Install tools for GitHub Actions on Linux: scripts/ci-tools.sh k3d k6 helm trivy terraform
# Every download is checked against the checksum written here.
set -euo pipefail

BIN="$HOME/.local/bin"
mkdir -p "$BIN"
cd "$(mktemp -d)"

fetch() { # fetch <url> <sha256>
  curl --silent --show-error --fail --location --retry 3 --output download "$1"
  echo "$2  download" | sha256sum --check --quiet
}

for tool in "$@"; do
  case "$tool" in
    k3d)
      fetch https://github.com/k3d-io/k3d/releases/download/v5.9.0/k3d-linux-amd64 \
        06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0
      install download "$BIN/k3d"
      ;;
    k6)
      fetch https://github.com/grafana/k6/releases/download/v2.4.0/k6-v2.4.0-linux-amd64.tar.gz \
        5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87
      tar -xzf download --strip-components 1 -C "$BIN" k6-v2.4.0-linux-amd64/k6
      ;;
    helm)
      fetch https://get.helm.sh/helm-v4.3.3-linux-amd64.tar.gz \
        6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
      tar -xzf download --strip-components 1 -C "$BIN" linux-amd64/helm
      ;;
    trivy)
      fetch https://github.com/aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_Linux-64bit.tar.gz \
        c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6
      tar -xzf download -C "$BIN" trivy
      ;;
    terraform)
      fetch https://releases.hashicorp.com/terraform/1.17.3/terraform_1.17.3_linux_amd64.zip \
        c020da3e2b9e6ab1484119034bfe4233aa2b1669fc10e2455edded020ccd0510
      unzip -q -o download terraform -d "$BIN"
      ;;
    *)
      echo "Unknown tool: $tool" >&2
      exit 1
      ;;
  esac
done
echo "$BIN" >>"$GITHUB_PATH"
