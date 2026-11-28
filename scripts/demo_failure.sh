#!/usr/bin/env bash
# Live demo: foreign-service failure handled gracefully + security measures + rate limit.
#
# Needs the API, the mock notifier and the worker running, e.g.
#   docker compose up --build                       (then:)
#   OUTBOX="docker compose exec -T api python scripts/outbox.py" bash scripts/demo_failure.sh
# or locally (three terminals: uvicorn app.main:app / uvicorn mock_notifier.app:app --port 9000 /
# python -m app.worker), then:  bash scripts/demo_failure.sh
#
# Env: BASE_URL (default http://localhost:8000), NOTIFIER (default http://localhost:9000),
#      OUTBOX (command that runs scripts/outbox.py against the same DB), SEED_PASSWORD.
# Use a freshly seeded database (it books s_demo_math1, s_demo_comp1, s_demo_phys1).
set -u
B="${BASE_URL:-http://localhost:8000}"
N="${NOTIFIER:-http://localhost:9000}"
OUTBOX="${OUTBOX:-python scripts/outbox.py}"
PW="${SEED_PASSWORD:-lockin-demo}"
RUN="$(date +%s)"

step() { printf '\n\033[1m=== %s\033[0m\n' "$1"; }
pause() { python3 -c "import time; time.sleep($1)"; }
login() {
  curl -s -X POST "$B/auth/login" -H 'Content-Type: application/json' \
       -d "{\"username\":\"$1\",\"password\":\"$PW\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["accessToken"])'
}
mode() { curl -s -X POST "$N/control" -H 'Content-Type: application/json' -d "$1" >/dev/null; echo "provider mode -> $1"; }
book() {  # book <token> <slot> <key>
  curl -s -o /dev/null -w "POST /slots/$2/appointments -> %{http_code}\n" -X POST "$B/slots/$2/appointments" \
       -H "Authorization: Bearer $1" -H "Idempotency-Key: $3" -H "X-Correlation-ID: demo-$3"
}

SB=$(login student_b) || { echo "Login failed: is the API at $B running and seeded?"; exit 1; }
curl -s -X POST "$N/reset" >/dev/null || { echo "Mock notifier not reachable at $N"; exit 1; }

step "1. Happy path: booking commits, the worker delivers the notification off the request path"
book "$SB" s_demo_math1 "ok-$RUN"
pause 3
curl -s "$N/notifications" | python3 -c 'import sys,json; [print("  delivered", d["idempotencyKey"], "corr", d["correlationId"]) for d in json.load(sys.stdin)]'

step "2. Provider DOWN (503): the booking still succeeds; the worker retries with backoff"
mode '{"mode":"fail"}'
book "$SB" s_demo_comp1 "down-$RUN"
for i in $(seq 1 20); do              # backoff 2s,4s,8s,16s (+jitter) -> dead within ~30s
  pause 3; echo "--- after $((i*3))s"; $OUTBOX | sed -n '1p;5p'
  $OUTBOX | head -1 | grep -q "dead=" && break
done
echo "--- dead letters (retries exhausted -> FAILED_MANUAL_AUDIT, booking NOT rolled back):"
$OUTBOX --dead
curl -s "$B/users/me/appointments" -H "Authorization: Bearer $SB" | python3 -c \
  'import sys,json; [print("  booking still", a["status"], a["appointmentId"], a["course"]) for a in json.load(sys.stdin) if a["slotId"]=="s_demo_comp1"]'

step "3. Human step: provider fixed, operator requeues the dead message, it is delivered once"
mode '{"mode":"ok"}'
ID=$($OUTBOX --dead | awk '$4 ~ /^[0-9]+$/ && /FAILED_MANUAL_AUDIT/ {print $1; exit}')
[ -n "${ID:-}" ] && $OUTBOX --requeue "$ID"
pause 3; $OUTBOX | sed -n '1p'
curl -s "$N/control"; echo

step "4. Forged token (signed with another key) -> 401"
FORGED=$(python3 -c "import jwt;print(jwt.encode({'sub':'u_student_a','exp':9999999999},'not-the-server-secret-0123456789abcdef','HS256'))")
curl -s -o /dev/null -w "GET /users/me/credits (forged) -> %{http_code}\n" "$B/users/me/credits" -H "Authorization: Bearer $FORGED"
NONE=$(python3 -c "import base64,json;b=lambda d:base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b'=').decode();print(b({'alg':'none'})+'.'+b({'sub':'u_student_a','exp':9999999999})+'.')")
curl -s -o /dev/null -w "GET /users/me/credits (alg:none) -> %{http_code}\n" "$B/users/me/credits" -H "Authorization: Bearer $NONE"

step "5. IDOR: student_b cancels student_a's appointment -> 403"
curl -s -X DELETE "$B/appointments/a_demo_1" -H "Authorization: Bearer $SB"; echo

step "6. Rate limit: a client hammering the booking endpoint gets 429 + Retry-After"
for i in $(seq 1 12); do
  curl -s -o /dev/null -w "  attempt $i -> %{http_code}\n" -X POST "$B/slots/s_demo_phys1/appointments" \
       -H "Authorization: Bearer $SB" -H "Idempotency-Key: burst-$RUN-$i"
done

printf '\nDone.\n'
