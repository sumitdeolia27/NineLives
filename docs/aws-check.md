# A check on real AWS, without Spot

On 2027-01-02 NineLives ran on real AWS servers in Mumbai for about half an hour. **No Spot server and no real Spot interruption was part of it**, because the account may not order Spot servers. The real lab, with 5 real interruptions, is still to do.

## What ran

- `infra/` created the lab: one t3.medium On-Demand server with k3s. The autopilot, from the published 1.0.0 image, ordered two more t3.small On-Demand servers itself.
- The app ran with 8 pods on these 3 servers, and k6 sent 50 requests a second from a laptop over the internet.
- Two times, a notice in the form that AWS uses was put into the queue by hand. Once, a server was terminated without any notice.

## Results

| Test | Failed requests | Server empty after | 3 servers and 8 pods ready after |
| --- | --- | --- | --- |
| No kill, 60 seconds | 0 of 3,001 | – | – |
| Notice 1 | 0 of 12,001 | 19.6 s | 45.3 s |
| Notice 2 | 0 of 12,001 | 15.2 s | 50.6 s |
| No notice | 19 of 12,001 | – | 48.3 s |

Three kills are far too few for a rate. They show that the parts work on AWS. For a measured comparison, see [results.md](results.md).

Also checked there:

- The lab's role could not terminate a server without the tag `project=ninelives`, nor the server the autopilot runs on.
- `make aws-down` deleted everything, and `make aws-status` then printed nothing.

## What it does not show

- Real Spot interruptions, and AWS's own notice travelling through EventBridge.
- Ordering Spot servers, or falling back from Spot to On-Demand.
- A server that dies at its deadline. The autopilot gives an On-Demand server back as soon as it is empty, so these died early.

The notices and the numbers came from a one-off script, and the lab was created with the steps of `make aws-up` but without its Spot checks. During the setup the laptop's internet address changed, which locked it out until the firewall rule was updated.
