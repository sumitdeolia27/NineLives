# NineLives

[![CI](https://github.com/sumitdeolia27/NineLives/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sumitdeolia27/NineLives/actions/workflows/ci.yml)

NineLives keeps a web app online while the cheap AWS Spot servers under it are taken away.

![The dashboard while a Spot server is killed: the app moves to other servers and no request fails](docs/demo.gif)

*One real kill on a laptop. The two-minute wait is sped up.*

```sh
make up      # create the local cluster and everything in it
make demo    # start traffic and open the dashboard; Ctrl+C stops both
make down    # delete it all
```

It costs ₹0 and needs no AWS account. First install [what it needs](#quick-start).

> **Status: version 1.0.0 is complete on a laptop.** It also passed [a short check on real AWS](docs/aws-check.md) with On-Demand servers, but it has **never met a real Spot interruption**, because the account used for this project may not order Spot servers. See the [limits](#limits) and the [changelog](CHANGELOG.md).

## Why

Spot servers cost up to 90% less than On-Demand servers, but AWS can reclaim one with two minutes of warning. NineLives catches that warning, moves the work to other servers and brings in a replacement.

The project exists to answer one question with a measured number:

**When a Spot server is killed, how many user requests fail with NineLives, and how many without it?**

Karpenter and the AWS Node Termination Handler already do this job in production. NineLives is a small, readable version, built to learn how it works and to measure it. Do not use it in production.

## Results

One Spot server is killed with 30 seconds of notice, 50 times without the autopilot and 50 times with it, on a laptop. The numbers come from [docs/results.md](docs/results.md), which the experiment script writes.

| Measure | Autopilot off | Autopilot on |
| --- | --- | --- |
| Runs with at least one failed request | 50 of 50 | 0 of 50 |
| Failed requests | 30,619 of 425,028 (7.20%) | 0 of 425,031 (0.00%) |
| Drain time: median, worst | 32.3 s, 35.9 s | 8.1 s, 10.9 s |
| Recovery time: median, worst | not within the run | 37.8 s, 46.3 s |

0 of 50 is not the same as never: a true rate of up to about 6% is still possible.

Without any notice, the autopilot cannot save every request. In 20 such kills, each run lost some: 648 of 140,007 requests (0.46%), and at most 42 in one run.

## Quick start

The demo simulates servers with [k3d](https://k3d.io) nodes. Install these first:

[Git](https://git-scm.com/downloads), [Docker](https://docs.docker.com/get-started/get-docker/), [k3d](https://k3d.io/stable/#installation), [kubectl](https://kubernetes.io/docs/tasks/tools/), [Helm](https://helm.sh/docs/intro/install/), [k6](https://grafana.com/docs/k6/latest/set-up/install-k6/), [uv](https://docs.astral.sh/uv/getting-started/installation/), [Node](https://nodejs.org/en/download) and make.

On Windows, one PowerShell command installs them all. Restart the computer afterwards, and run everything else in Git Bash:

```powershell
winget install Git.Git Docker.DockerDesktop k3d.k3d Kubernetes.kubectl Helm.Helm GrafanaLabs.k6 astral-sh.uv OpenJS.NodeJS.LTS ezwinports.make
```

Start Docker, then:

```sh
git clone https://github.com/sumitdeolia27/NineLives.git
cd NineLives
make up
make demo
```

The first `make up` downloads container images, so it takes a while: Prometheus and Grafana alone take about 2.4 GB of disk space. It ends with `Ready`.

`make demo` opens <http://127.0.0.1:8070/>. On the Servers page, press the kill button on a Spot server and watch the count of failed requests. Then switch the autopilot off on the Overview page and try again.

When you are done, press Ctrl+C and run `make down`. If something goes wrong, see the [runbook](docs/runbook.md).

## How it works

```mermaid
flowchart LR
    k6["k6 traffic<br/>50 requests a second"]
    dash["Dashboard<br/>kill button, score"]
    cloud["Cloud<br/>fake cloud on a laptop, or AWS"]
    subgraph cluster["Kubernetes cluster (k3s)"]
        traefik["Traefik front door<br/>on the On-Demand server"]
        app["App, 8 pods<br/>3 Spot servers, 1 On-Demand"]
        pilot["Autopilot"]
        prom["Prometheus, Grafana"]
    end
    k6 --> traefik --> app
    k6 -- failed requests --> dash
    k6 -- failed requests --> prom
    dash -- kill a Spot server --> cloud
    cloud -- notice --> pilot
    pilot -- new server --> cloud
    pilot -- moves pods --> app
    pilot -- drain time, cost --> prom
    prom -- graphs --> dash
```

Every second, the autopilot compares the servers that exist with the servers that should exist. When a notice arrives, it:

1. Blocks new pods on that server and orders a replacement at the same time.
2. Evicts the pods politely, with at most 2 of the 8 down at once.
3. Deletes any pod still there 10 seconds before the server dies.
4. Orders an On-Demand server if no Spot server can be had within 10 seconds.
5. Spreads the pods evenly again once the new server is ready, and removes the dead one.

It returns to Spot one server at a time, and only after Spot has been available for 5 minutes. Its state lives on the Kubernetes nodes and in the cloud, so it can restart in the middle of a drain.

The same autopilot code runs on the laptop and on AWS. Only the cloud behind it changes:

| | Laptop | AWS |
| --- | --- | --- |
| Servers | k3d nodes | EC2 instances from a launch template |
| Notices | A small fake cloud service | EventBridge and an SQS queue |

## Working today

| Command | What it does | Needs |
| --- | --- | --- |
| `make check` | Format, lint, types and tests | uv, make |
| `make up` | Create the local cluster (1 On-Demand and 3 Spot servers), the fake cloud, the autopilot, Prometheus, Grafana and the app at <http://127.0.0.1:8080/> | Docker, k3d, kubectl, Helm, uv, make |
| `make demo` | Start traffic for 2 hours and open the dashboard at <http://127.0.0.1:8070/>. It has a page each for the score, the servers, the activity and the same graphs as the Grafana board at <http://127.0.0.1:3000/> | k6, Node and a running cluster |
| `k6 run load/steady.js` | Send 50 requests a second for 5 minutes and count the failures | k6 and a running cluster |
| `uv run ninelives kill <server> [--no-notice]` | Take one Spot server away, after a notice or at once | A running cluster |
| `uv run ninelives autopilot on` / `off` | Switch the autopilot. Off, a server is replaced only after it has died | A running cluster |
| `uv run ninelives market --spot off` / `on` | Pretend that Spot has run out, or is back | A running cluster |
| `uv run ninelives experiment --runs 50` | Run [the experiment](#the-experiment) for about 6 hours, then write `docs/results.md` | k6 and a running cluster |
| `make baseline` | Measure one kill without the autopilot, then write `docs/baseline.md` | k6 and a fresh `make up` |
| `bash scripts/kill-check.sh` | Kill one server with the autopilot on, and fail if a single request fails | k6 and a running cluster |
| `make aws-up` / `aws-status` / `aws-down` | Create, list and delete [the AWS lab](#aws-lab-not-run-with-spot-yet) | Terraform, the AWS CLI after `aws login`, and money |
| `uv run ninelives aws-experiment --runs 5` | Send 5 real Spot interruptions, then write `docs/aws-results.md` | A running AWS lab and k6 |
| `bash scripts/aws-tag-check.sh` | Prove that the lab cannot destroy a server without its tag | A running AWS lab |
| `make down` | Stop the fake cloud and delete the cluster | k3d, uv, make |
| `make spike` | Kill and replace a k3d node 5 times, then write `docs/spike.md` | Docker, k3d, kubectl, make |

On Windows, run these from Git Bash.

The cluster has its own kubeconfig, so your default `kubectl` context does not change. To look inside:

```sh
export KUBECONFIG=.ninelives/kubeconfig
kubectl get pods -o wide
kubectl -n ninelives logs autopilot-0    # what the autopilot did, and when
```

## CI

Every pull request runs three jobs on GitHub Actions, in [`ci.yml`](.github/workflows/ci.yml):

- **check:** `make check`, the dashboard build and Helm lint.
- **images:** build both images and scan them. A high or critical hole that already has a fix stops the change.
- **kill:** create the real k3d cluster, kill one server under traffic, and fail if a single request fails.

A tag such as `v1.0.0` runs the same jobs, then publishes both images to `ghcr.io`. Every action is pinned to a commit SHA, and every downloaded tool to a checksum.

## Settings

Settings live in `ninelives.toml`. Run `make down` and `make up` after a change.

| Setting | Default | Meaning |
| --- | --- | --- |
| `spot_servers` | 3 | Spot servers to keep |
| `on_demand_floor` | 1 | On-Demand servers that always run |
| `notice_seconds` | 120 | Warning time in the fake cloud |
| `force_before_seconds` | 10 | Seconds before the deadline when remaining pods are deleted |
| `spot_wait_seconds` | 10 | Wait before falling back to On-Demand |
| `spot_return_seconds` | 300 | How long Spot must be back before returning to it |

## The experiment

The same kill is run 50 times with the autopilot off and 50 times with it on, in a random order with a fixed seed. Traffic is a constant 50 requests a second. A request counts as failed if it returns an error or a 5xx, or takes more than 2 seconds.

- Each kill gives 30 seconds of notice, which is harder than the two minutes AWS gives.
- Automatic retries are off in both groups.
- Every run is published, including the bad ones.
- Another 20 kills with no notice at all, with the autopilot on, are reported in their own table.
- A run does not count if requests failed before the kill, or if k6 could not send them all. It is still published, and then repeated.

`--seed` fixes the order and which server dies (default 2027). Stop it with Ctrl+C at any time: the same command goes on where it stopped. Leave the cluster alone while it runs, and keep the laptop awake.

## Expected savings

These are calculated from Mumbai `t3.small` prices seen in December 2026 ($0.0224 an hour On-Demand, $0.0081 Spot), not measured. Spot prices move.

| Servers | USD per hour | All On-Demand | Saved |
| --- | --- | --- | --- |
| 1 On-Demand + 3 Spot | 0.0467 | 0.0896 | 47.9% |
| 2 On-Demand + 2 Spot | 0.0610 | 0.0896 | 31.9% |
| 4 On-Demand | 0.0896 | 0.0896 | 0% |

## AWS lab (not run with Spot yet)

This lab is meant to repeat the test with real Spot interruptions. That has not happened yet. Its parts have worked on real AWS once, with On-Demand servers and hand-made notices: 2 kills with a notice failed 0 requests, and 1 without failed 19 of 12,001. See [the check](docs/aws-check.md). The interruptions are to be sent by AWS Fault Injection Service. Terraform in `infra/` creates a network, one On-Demand server with k3s, a queue for the notices and the permissions. The autopilot then orders the 3 Spot servers itself. Only your own internet address can reach the lab. An account from the new AWS sign-up may not order Spot servers, on the free plan or the paid plan, until its owner activates advanced features. `make aws-up` checks this first and stops before it creates anything.

> **This part costs money.** The estimate is about ₹140 for three hours. Left running for a month, it would cost about ₹7,500, so run `make aws-down` the same day and check that `make aws-status` prints nothing. As a safety net, each server deletes itself after 5 hours.

## Safety

A tool with a kill button must only be able to kill its own lab.

- It only touches servers tagged `project=ninelives`. On AWS, the IAM policy enforces the same tag.
- The kill command refuses On-Demand servers.
- The dashboard listens on `127.0.0.1` only, checks the Host header, and needs a token for every button press.
- No AWS keys are stored. The laptop signs in with `aws login`, and servers use an instance role.
- The AWS lab never creates more than 6 servers.

## Limits

- **The On-Demand server is a single point of failure.** It holds the control plane and the front door. If it dies, the app goes down.
- **Not proven with real Spot servers.** The results table comes from a laptop that simulates servers. On AWS there was only a short check without Spot.
- **Some servers vanish without notice.** AWS sends notices on a best effort basis. NineLives still replaces the server, but some requests will fail.
- **Stateless apps only.** Databases and anything else that stores data on a Spot server are not protected.
- **One app, one cluster, one region, one cloud.**

## Roadmap

- [x] **Phase 0:** repo, checks and proof that servers can be swapped
- [x] **Phase 1:** cluster, app and steady traffic
- [x] **Phase 2:** fake cloud, and the damage a kill does without the autopilot
- [x] **Phase 3:** autopilot that empties and replaces a server
- [x] **Phase 4:** On-Demand fallback, return to Spot, savings
- [x] **Phase 5:** dashboard, kill button and Grafana (first full demo)
- [x] **Phase 6:** CI/CD on GitHub Actions
- [x] **Phase 7:** 100-kill experiment and results
- [ ] **Phase 8:** real Spot interruptions on AWS. Only checked with On-Demand servers so far
- [ ] **Phase 9:** final README, [runbook](docs/runbook.md), [changelog](CHANGELOG.md), version 1.0.0

The full design, with the "done when" checks for each phase, is in the [specification](NineLives%20project%20specification%20%E2%80%93%20Specification.pdf).

## Licence

[MIT](LICENSE)
