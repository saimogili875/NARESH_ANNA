import http from 'k6/http';
import { check, sleep } from 'k6';
import { Rate, Trend } from 'k6/metrics';

/*
 * k6 Load Test for Sri NRI Online Exam CBT (50, 100, and 200 students)
 *
 * Run examples:
 *   k6 run -e BASE_URL=http://localhost:8000 -e EXAM_ID=1 --vus 50  --iterations 50  loadtests/k6_exam_load.js
 *   k6 run -e BASE_URL=http://localhost:8000 -e EXAM_ID=1 --vus 100 --iterations 100 loadtests/k6_exam_load.js
 *   k6 run -e BASE_URL=http://localhost:8000 -e EXAM_ID=1 --vus 200 --iterations 200 loadtests/k6_exam_load.js
 */

export const errorRate = new Rate('exam_errors');
export const paperLoadDuration = new Trend('paper_load_ms');
export const autosaveDuration = new Trend('autosave_ms');

export const options = {
  thresholds: {
    exam_errors: ['rate<0.02'],
    http_req_duration: ['p(95)<2000'],
  },
};

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
const EXAM_ID = __ENV.EXAM_ID || '1';
const PASSWORD = __ENV.STUDENT_PASSWORD || 'TestPass123!';
const ADM_PREFIX = __ENV.ADM_PREFIX || '26NRI';

function extractCsrf(html) {
  const m = html.match(/name="csrfmiddlewaretoken" value="([^"]+)"/);
  return m ? m[1] : '';
}

export default function () {
  const idx = __VU;
  const admNo = `${ADM_PREFIX}${String(idx).padStart(4, '0')}`;

  // 1. Login page + POST login
  const loginGet = http.get(`${BASE_URL}/exam/login/`);
  const csrf1 = extractCsrf(loginGet.body);
  const loginRes = http.post(
    `${BASE_URL}/exam/login/`,
    {
      csrfmiddlewaretoken: csrf1,
      admission_number: admNo,
      password: PASSWORD,
    },
    { redirects: 0 }
  );
  const loginOk = check(loginRes, { 'login 302': (r) => r.status === 302 });
  errorRate.add(!loginOk);
  if (!loginOk) return;

  // 2. Instructions + Start (enters queue or CBT)
  const instGet = http.get(`${BASE_URL}/exam/${EXAM_ID}/instructions/`);
  const csrf2 = extractCsrf(instGet.body);
  const startRes = http.post(
    `${BASE_URL}/exam/${EXAM_ID}/instructions/`,
    { csrfmiddlewaretoken: csrf2, declaration: '1' },
    { redirects: 0 }
  );

  // 3. Poll waiting room if queued
  if (startRes.status === 302 && startRes.headers['Location'] && startRes.headers['Location'].includes('waiting-room')) {
    for (let i = 0; i < 30; i++) {
      sleep(2);
      const poll = http.get(`${BASE_URL}/exam/${EXAM_ID}/waiting-room/status/`);
      if (poll.status === 200 && poll.json('admitted') === true) {
        break;
      }
    }
  }

  // 4. Load entire paper in one request
  const takeRes = http.get(`${BASE_URL}/exam/take/${EXAM_ID}/`);
  paperLoadDuration.add(takeRes.timings.duration);
  const takeOk = check(takeRes, { 'paper loaded 200': (r) => r.status === 200 });
  errorRate.add(!takeOk);
  if (!takeOk) return;

  const csrf3 = extractCsrf(takeRes.body);
  const qMatch = takeRes.body.match(/"id":\s*(\d+)/);
  const qid = qMatch ? Number(qMatch[1]) : 1;

  // 5. Small autosave request
  const saveRes = http.post(
    `${BASE_URL}/exam/take/${EXAM_ID}/autosave/`,
    JSON.stringify({
      items: [{
        question_id: qid,
        selected_answer: 'A',
        state: 'answered',
        delta_seconds: 5,
        action: 'save_next',
      }],
    }),
    {
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrf3,
      },
    }
  );
  autosaveDuration.add(saveRes.timings.duration);
  errorRate.add(!check(saveRes, { 'autosave 200': (r) => r.status === 200 }));

  // 6. Submit exam
  const subRes = http.post(
    `${BASE_URL}/exam/take/${EXAM_ID}/submit/`,
    { csrfmiddlewaretoken: csrf3, auto: '0' },
    { redirects: 0 }
  );
  errorRate.add(!check(subRes, { 'submit 302': (r) => r.status === 302 }));
}
