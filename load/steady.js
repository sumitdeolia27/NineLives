// Steady traffic: 50 requests a second, whatever the app does.
// Run: k6 run load/steady.js   Options: -e DURATION=5m -e URL=http://127.0.0.1:8080/
import http from "k6/http";
import { Counter } from "k6/metrics";

const URL = __ENV.URL || "http://127.0.0.1:8080/";
const failed = new Counter("failed_requests");

export const options = {
  scenarios: {
    steady: {
      executor: "constant-arrival-rate",
      rate: 50,
      timeUnit: "1s",
      duration: __ENV.DURATION || "5m",
      preAllocatedVUs: 50,
      // Enough for every request to hang until its timeout.
      maxVUs: 200,
    },
  },
  thresholds: {
    failed_requests: ["count==0"],
    // A request that was never sent must not look like a success.
    dropped_iterations: ["count==0"],
  },
};

export default function () {
  // Slower than 2 seconds counts as failed. k6 does not retry.
  const response = http.get(URL, { timeout: "2s" });
  const ok = response.status === 200;
  failed.add(ok ? 0 : 1);
  if (!ok) {
    console.warn(`FAILED at ${Date.now()}: status ${response.status} ${response.error}`);
  }
}
