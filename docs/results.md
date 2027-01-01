# Results

Written by `ninelives experiment --runs 50 --sudden 20 --seed 2027`. Do not edit by hand.
Runs from 2027-01-01 to 2027-01-01, on a laptop with k3d. Every run, the bad ones too, is in [results.csv](results.csv).

## One kill with 30 seconds of notice

| Measure | Autopilot off | Autopilot on |
| --- | --- | --- |
| Runs with at least one failed request | 50 of 50 | 0 of 50 |
| Failed requests, all runs together | 30,619 of 425,028 (7.20%) | 0 of 425,031 (0.00%) |
| Failed requests in one run: median, worst | 622.5, 676 | 0, 0 |
| Drain time: median, worst | 32.3 s, 35.9 s | 8.1 s, 10.9 s |
| Recovery time: median, worst | not within the run, 50 of 50 | 37.8 s, 46.3 s |

With the autopilot on, 0 of 50 runs had a failed request. That is not the same as never: with 50 runs, a true rate of up to about 6% is still possible.

## One kill without any notice

The autopilot is on, but nobody warns it.

| Measure | Autopilot on |
| --- | --- |
| Runs with at least one failed request | 20 of 20 |
| Failed requests, all runs together | 648 of 140,007 (0.46%) |
| Failed requests in one run: median, worst | 33, 42 |
| Recovery time: median, worst | 23.5 s, 58.3 s |

## How it was measured

- Each run starts with 4 servers and 2 app pods on each. k6 sends 50 requests a second for 20 seconds, then one random Spot server is killed. The traffic goes on for 120 seconds after the server is gone.
- A request fails if it gets an error or anything but status 200, or takes more than 2 seconds. Nothing retries.
- Drain time: from the notice until the last app pod has left the server. A server that dies with its pods counts as empty at that moment.
- Recovery time: from the notice, or from the kill if there was none, until 8 app pods are ready on 4 servers.

## Runs that do not count

3 runs were repeated:

- Run 101: k6 could not send 2959 requests
- Run 101: the lab did not settle
- Run 101: the lab did not settle
