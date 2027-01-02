# Changelog

## Unreleased

- A short check on real AWS with On-Demand servers. See [what it showed](docs/aws-check.md). Real Spot interruptions are still to do.

## 1.0.0 (2027-01-01)

The first version. It is complete on a laptop. The AWS part is written but has never run on real AWS.

- **Autopilot:** empties a Spot server before it dies, orders a replacement at the same moment, falls back to On-Demand when Spot runs out, and returns to Spot later.
- **Fake cloud:** gives a laptop Spot servers, notices and sudden deaths, with k3d nodes as servers.
- **Dashboard:** a kill button, the autopilot switch, and a page each for the score, the servers, the activity and the graphs. Prometheus and Grafana run next to it.
- **Experiment:** the same kill 50 times with the autopilot and 50 times without it, and 20 more kills without a notice. See [the results](docs/results.md).
- **CI:** every pull request runs the checks, scans both images and kills a real server under traffic. A version tag publishes the images.
- **AWS lab, never run:** Terraform, the AWS side of the autopilot, and commands to create, list and delete the lab. The account used for this project may not order Spot servers.
