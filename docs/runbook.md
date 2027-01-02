# Runbook

What to check, and what to do, when something goes wrong. Run everything from the repo's main folder, on Windows in Git Bash.

## First look

```sh
export KUBECONFIG=.ninelives/kubeconfig
kubectl get nodes -L pool                        # 4 servers, all Ready
kubectl get pods -o wide                         # 8 app pods, 2 on each server
kubectl -n ninelives get pods                    # autopilot-0, prometheus and grafana, all Running
kubectl -n ninelives logs autopilot-0 --tail 30  # what the autopilot did, and when
tail -30 .ninelives/fakecloud.log                # what the fake cloud did
```

To test the whole chain in about 3 minutes, run `bash scripts/kill-check.sh`. It ends with `OK` or `FAIL`.

## Something is wrong

| What you see | Why | What to do |
| --- | --- | --- |
| `make up` or `make down` cannot reach Docker | Docker is not running | Start Docker, wait until `docker ps` answers, then run it again |
| `The cluster already exists` | An older cluster is still there | `make down`, then `make up` |
| `make up` stops halfway | Often a slow download, or a full disk | `make down`, then `make up`. Images that Docker already has are not downloaded again |
| A port is already in use | Another program uses 8080, 8070, 8090, 9090, 3000, 5111 or 6565 | Stop that program, then `make down` and `make up` |
| `The app does not answer` from `make demo` | There is no cluster | `make up` |
| Nothing works after the computer restarted | The fake cloud ran in the background and is gone | `make down`, then `make up` |
| The dashboard says its numbers are old | It cannot reach the fake cloud or the cluster | Read the reason next to it, then take the first look above |
| A dead server is not replaced | The autopilot is off or restarting, or the fake cloud is gone | `uv run ninelives autopilot on`, then read both logs |
| A replacement is On-Demand, not Spot | Spot was not available for 10 seconds | `uv run ninelives market --spot on`. It returns to Spot after 5 minutes |
| Requests fail during a kill | The autopilot was off, the server died without a notice, or the laptop is overloaded | Check the switch in the dashboard, then the autopilot's log |
| The experiment repeats many runs | The laptop slept or was busy | Stop it with Ctrl+C, keep the laptop awake and run the same command again. It goes on where it stopped |

## Start again from nothing

```sh
make down
make up
```

This deletes the cluster, with its history and cost numbers. The results in `docs/` and the experiment's runs in `.ninelives/` stay.

## The AWS lab

It has run only once, [without Spot](aws-check.md). Every minute it exists costs money.

1. `aws login`, and set a budget alert in the AWS console.
2. `make aws-up`. It stops before it creates anything if the account may not order Spot servers.
3. `make aws-down` the same day, even if something failed halfway.
4. `make aws-status` must print nothing. An error is not the same as nothing: run it again until it works.

If the lab stops answering, your internet address may have changed, which is common on mobile internet. Only the address that created the lab may enter. Run `make aws-down` and create the lab again. `make aws-down` itself works from any address.

If `make aws-down` fails, run it again. If it still fails, open the EC2 console in Mumbai (`ap-south-1`) and terminate every server tagged `project=ninelives` first, because servers cost the most. Then delete the rest that `make aws-status` lists.

## Publish a version

1. Set the version in `pyproject.toml`, run `uv lock`, and describe it in `CHANGELOG.md`.
2. Merge that to `main` through a pull request.
3. Tag it: `git switch main`, `git pull`, `git tag v1.0.0`, `git push origin v1.0.0`.

GitHub Actions then runs every check again and publishes both images to `ghcr.io`. If a check fails, nothing is published.
