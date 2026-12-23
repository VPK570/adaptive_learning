// k6 load test for the real chat path: WebSocket /query/ws (JWT checked in the handshake).
// One VU = one student: connect -> auth -> one query -> stream to done -> think time.
//
// Usage (normally via run.sh):
//   k6 run loadtest/query_ws.js -e BASE_URL=http://localhost:8080 -e VUS=10 \
//     -e DURATION=90s -e COURSE=BAHUM111 -e RUN_ID=myrun
import http from 'k6/http';
import ws from 'k6/ws';
import { sleep } from 'k6';
import { Trend, Counter, Rate } from 'k6/metrics';

const BASE = (__ENV.BASE_URL || 'http://localhost:8080').replace(/\/$/, '');
const WS_URL = BASE.replace(/^http/, 'ws') + '/query/ws';
const COURSE = __ENV.COURSE || 'BAHUM111';
const USER = __ENV.TEST_USER || 'faculty@test.com';
const PASS = __ENV.TEST_PASS || 'password123';
const THINK = Number(__ENV.THINK || 25);
const RUN_ID = (__ENV.RUN_ID || String(Date.now())).replace(/[^a-zA-Z0-9_-]/g, '');
const QUERY_TIMEOUT_MS = Number(__ENV.QUERY_TIMEOUT_MS || 180000);

const ttft = new Trend('lt_ttft', true);
const e2e = new Trend('lt_e2e', true);
const tokps = new Trend('lt_tokps', false);
const tokens = new Counter('lt_tokens_total');
const queries = new Counter('lt_queries_total');
const errorRate = new Rate('lt_error_rate');
const errors = new Counter('lt_errors_total');
// Every question is about the course, so a refusal means a check failed or timed out under load.
const refusedRate = new Rate('lt_refused_rate');
// Answers the grounding check didn't confirm: ones it disagreed with, and ones it never got to.
const unverifiedRate = new Rate('lt_unverified_rate');

export const options = {
  vus: Number(__ENV.VUS || 5),
  // ITERATIONS: a fixed number of questions in total (the warm-up) instead of a duration.
  ...(__ENV.ITERATIONS ? { iterations: Number(__ENV.ITERATIONS), duration: '10m' } : { duration: __ENV.DURATION || '90s' }),
  thresholds: __ENV.WARMUP ? {} : {
    lt_ttft: ['p(95)<10000'],
    lt_tokps: ['p(50)>15'],
    lt_error_rate: ['rate<0.05'],
  },
};

const QUESTIONS = [
  'What is psychology and why is it considered a science?',
  'Explain the cognitive and neurobiological approaches to psychology.',
  'How do the behavioral and humanistic perspectives differ?',
  'What are the main contemporary approaches in psychology?',
  'Describe the main methods used in psychological research.',
  'What is motivation and what are its main types?',
  'Explain the physiology of motivation.',
  'How does classical conditioning work? Give an example.',
  'What is operant conditioning and how does reinforcement shape behavior?',
  'Explain social learning theory and insight learning.',
  'What factors influence personality development?',
  'How do self-esteem, self-regulation and self-presentation differ?',
  'What are emotions and what types of emotions exist?',
  'Explain emotional intelligence and its main components.',
  'What is the difference between emotion and emotional intelligence?',
  'Summarize the major theories of intelligence.',
  'What is mental health and which factors affect it?',
  'How do psychologists measure intelligence?',
  'What is the role of the unconscious in psychoanalytic theory?',
  'How does the psychoanalytic approach explain personality?',
];

export function setup() {
  const login = http.post(
    `${BASE}/auth/login`,
    { username: USER, password: PASS },
    { headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, tags: { name: 'login' } },
  );
  if (login.status !== 200) {
    throw new Error(`login failed: HTTP ${login.status} ${String(login.body).slice(0, 200)}`);
  }
  const token = login.json('access_token');
  const headers = { Authorization: `Bearer ${token}` };

  const courses = http.get(`${BASE}/courses`, { headers, tags: { name: 'courses' } });
  if (courses.status !== 200) throw new Error(`/courses failed: HTTP ${courses.status}`);
  const list = courses.json();
  if (!Array.isArray(list) || !list.some((c) => c.course_code === COURSE)) {
    throw new Error(`${USER} cannot see course ${COURSE} (access changed?)`);
  }

  const stats = http.get(`${BASE}/stats?course_code=${COURSE}`, { headers, tags: { name: 'stats' } });
  if (stats.status === 200) {
    console.log(`[setup] course=${COURSE} chunks=${stats.json('total_chunks')} images=${stats.json('image_chunks')}`);
  }
  console.log(`[setup] target=${WS_URL} vus=${options.vus}`);
  return { token };
}

export default function (data) {
  const session = `lt-${RUN_ID}-${__VU}`; // <= 50 chars (sanitize_id limit)
  const question = QUESTIONS[(__VU + __ITER) % QUESTIONS.length];
  let sentAt = 0;
  let firstAt = 0;
  let doneAt = 0;
  let tok = 0;
  let failed = false;

  // The JWT is checked in the handshake (offered as subprotocols "bearer, <jwt>").
  const params = {
    tags: { name: 'query-ws' },
    headers: { 'Sec-WebSocket-Protocol': `bearer, ${data.token}` },
  };
  ws.connect(WS_URL, params, (socket) => {
    socket.on('message', (raw) => {
      let msg;
      try {
        msg = JSON.parse(raw);
      } catch {
        return;
      }
      if (msg.type === 'auth_ok') {
        sentAt = Date.now();
        socket.send(
          JSON.stringify({
            type: 'query',
            data: {
              question,
              course_code: COURSE,
              session_id: session,
              language: 'English',
              top_k: 5,
            },
          }),
        );
      } else if (msg.type === 'content') {
        if (!firstAt) {
          firstAt = Date.now();
          ttft.add(firstAt - sentAt);
        }
        tok += 1;
        tokens.add(1);
      } else if (msg.type === 'metadata') {
        refusedRate.add(msg.out_of_scope ? 1 : 0);
        unverifiedRate.add(msg.verified ? 0 : 1);
      } else if (msg.type === 'done') {
        doneAt = Date.now();
        socket.close();
      } else if (msg.type === 'error') {
        failed = true;
        errors.add(1, { reason: String(msg.content || 'app_error').slice(0, 40) });
        socket.close();
      }
    });

    socket.on('error', () => {
      failed = true;
      errors.add(1, { reason: 'ws_error' });
      socket.close();
    });

    socket.setTimeout(() => {
      failed = true;
      errors.add(1, { reason: 'timeout' });
      socket.close();
    }, QUERY_TIMEOUT_MS);
  });

  const ok = !failed && doneAt > 0 && firstAt > 0;
  errorRate.add(ok ? 0 : 1);
  if (ok) {
    queries.add(1);
    e2e.add(doneAt - sentAt);
    tokps.add(tok / (Math.max(doneAt - firstAt, 1) / 1000));
  }

  sleep(THINK * (0.7 + Math.random() * 0.6));
}
