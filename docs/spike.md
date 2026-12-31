# Spike: can a killed k3d node be replaced?

Written by `scripts/spike.sh` on 2026-12-31. Do not edit by hand.

Yes, 5 times out of 5. Each new node became `Ready` and ran a pod.

Seconds from ordering a node to `Ready`:

| Round | First node | Replacement |
| --- | --- | --- |
| 1 | 6.6 | 6.6 |
| 2 | 6.8 | 7.0 |
| 3 | 6.5 | 6.4 |
| 4 | 6.5 | 6.4 |
| 5 | 6.2 | 6.1 |

Slowest: 7.0 seconds. Rule 4 waits 10 seconds for a Spot server.

Tools: k3d version v5.9.0 k3s version v1.35.5-k3s1 (default) 
