# Baseline: one kill without the autopilot

Written by `scripts/baseline.sh` on 2026-12-31. Do not edit by hand.
This is a single kill, not the experiment. It only shows the damage NineLives has to prevent.

| Measure | Value |
| --- | --- |
| Failed requests | 564 of 16001 |
| First failure | 121 seconds after the notice |
| Last failure | 168 seconds after the notice |
| App pods on the killed server | 2 of 8 |
| Notice to server gone | 122 seconds |
| Server gone to replacement `Ready` | 9 seconds |
