// k6 load test for a staging deployment (PostgreSQL), complementing
// loadtest/run_load.py, which measures a local SQLite build.
//
//   k6 run -e BASE_URL=https://staging.example.test -e TOKEN=<store-gm access token> \
//          -e STORE_ID=<store id in that token's org> loadtest/ingestion.k6.js
//
// The token must belong to an organization-scoped store role. Thresholds make
// the run fail (non-zero exit) when latency or error budgets are exceeded, so
// this can gate a release.
import http from 'k6/http';
import { check } from 'k6';
import { uuidv4 } from 'https://jslib.k6.io/k6-utils/1.4.0/index.js';

const BASE_URL = __ENV.BASE_URL;
const HEADERS = { Authorization: `Bearer ${__ENV.TOKEN}`, 'Content-Type': 'application/json' };

export const options = {
  scenarios: {
    ingest: {
      executor: 'ramping-arrival-rate', // open model: arrivals do not wait for responses
      startRate: 10,
      timeUnit: '1s',
      preAllocatedVUs: 50,
      maxVUs: 400,
      stages: [
        { target: 50, duration: '1m' },
        { target: 200, duration: '2m' },
        { target: 200, duration: '2m' },
        { target: 0, duration: '30s' },
      ],
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    'http_req_duration{scenario:ingest}': ['p(95)<250', 'p(99)<600'],
  },
};

export default function () {
  const body = JSON.stringify({
    source: 'k6',
    source_event_id: uuidv4(),
    store_id: Number(__ENV.STORE_ID),
    event_type: 'created',
    occurred_at: new Date().toISOString(),
    order_value: 412.5,
  });
  const res = http.post(`${BASE_URL}/api/v1/ingestion/orders`, body, { headers: HEADERS });
  check(res, { 'accepted (201)': (r) => r.status === 201 });
}
