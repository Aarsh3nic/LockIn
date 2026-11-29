#!/usr/bin/env bash
# End-to-end curl walkthrough of the LockIn API (milestone scenarios).
#
#   bash scripts/demo_curl.sh                       # against http://localhost:8000
#   bash scripts/demo_curl.sh http://host:port      # or another URL
#
# Run it on a FRESHLY SEEDED database (it books s_demo_math1 and s_demo_comp1).
# Needs: curl and python3 (used only to read JSON). Password = SEED_PASSWORD (default lockin-demo).
# Bookings are spread over students so the per-user rate limit (burst 10) is not hit.
set -u
B="${1:-${BASE_URL:-http://localhost:8000}}"
PW="${SEED_PASSWORD:-lockin-demo}"
RUN="$(date +%s)"   # makes the idempotency keys unique per run

json() { python3 -c "import sys,json; print(json.load(sys.stdin)$1)"; }
login() {
  curl -s -X POST "$B/auth/login" -H 'Content-Type: application/json' \
       -d "{\"username\":\"$1\",\"password\":\"$PW\"}" | json '["accessToken"]'
}
step() { printf '\n=== %s\n' "$1"; }

step "0. Log in (student_a, student_b, tutor_1, tutor_2)"
A=$(login student_a) && SB=$(login student_b) && T1=$(login tutor_1) && T2=$(login tutor_2) \
  || { echo "Login failed: is the server running at $B and the database seeded?"; exit 1; }
echo "tokens received"

step "1. Public slot listing (no token)  -> 200"
curl -s "$B/slots?courseCode=MATH%20204" | head -c 300; echo

step "2. Book s_demo_math1 as student_b with Idempotency-Key k1-$RUN  -> 201"
curl -s -i -X POST "$B/slots/s_demo_math1/appointments" \
     -H "Authorization: Bearer $SB" -H "Idempotency-Key: k1-$RUN" | grep -iE '^HTTP|idempotent|appointmentId'

step "3. Retry the SAME request (same key)  -> 201 again + Idempotent-Replayed: true, charged once"
curl -s -i -X POST "$B/slots/s_demo_math1/appointments" \
     -H "Authorization: Bearer $SB" -H "Idempotency-Key: k1-$RUN" | grep -iE '^HTTP|idempotent|appointmentId'

step "4. Same key, different slot  -> 422 idempotency_key_reused"
curl -s -X POST "$B/slots/s_demo_math2/appointments" \
     -H "Authorization: Bearer $SB" -H "Idempotency-Key: k1-$RUN"; echo

step "5. No Idempotency-Key  -> 400 idempotency_key_required"
curl -s -X POST "$B/slots/s_demo_math2/appointments" -H "Authorization: Bearer $SB"; echo

step "6. Another student books the taken slot  -> 409 slot_already_booked"
curl -s -X POST "$B/slots/s_demo_math1/appointments" \
     -H "Authorization: Bearer $A" -H "Idempotency-Key: other-$RUN"; echo

step "7. Body studentId != token user  -> 403"
curl -s -o /dev/null -w '%{http_code}\n' -X POST "$B/slots/s_demo_math2/appointments" \
     -H "Authorization: Bearer $SB" -H "Idempotency-Key: claim-$RUN" \
     -H 'Content-Type: application/json' -d '{"studentId":"u_student_a"}'

step "8. IDOR: student_b cancels student_a's appointment a_demo_1  -> 403 forbidden"
curl -s -X DELETE "$B/appointments/a_demo_1" -H "Authorization: Bearer $SB"; echo

step "9. 24-hour rule: student_a cancels a_demo_soon (starts in ~3h)  -> 409 too_late_to_cancel"
curl -s -X DELETE "$B/appointments/a_demo_soon" -H "Authorization: Bearer $A"; echo

step "10. No token / forged token  -> 401 / 401"
curl -s -o /dev/null -w '%{http_code}\n' "$B/users/me/credits"
curl -s -o /dev/null -w '%{http_code}\n' "$B/users/me/credits" \
     -H 'Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1X3N0dWRlbnRfYSJ9.forged'

step "11. Unknown JSON field  -> 422 validation_error"
curl -s -o /dev/null -w '%{http_code}\n' -X POST "$B/auth/login" \
     -H 'Content-Type: application/json' -d '{"username":"x","password":"y","admin":true}'

step "12. tutor_2 edits tutor_1's slot  -> 403"
curl -s -o /dev/null -w '%{http_code}\n' -X PATCH "$B/slots/s_demo_math2" \
     -H "Authorization: Bearer $T2" -H 'Content-Type: application/json' -d '{"location":"hijack"}'

step "13. tutor_1 edits their own BOOKED slot s_demo_math1  -> 409"
curl -s -o /dev/null -w '%{http_code}\n' -X PATCH "$B/slots/s_demo_math1" \
     -H "Authorization: Bearer $T1" -H 'Content-Type: application/json' -d '{"location":"Room 9"}'

step "14. tutor_1 publishes a new slot  -> 201"
# random free hour, so a rerun doesn't clash with the slot published last time (409 schedule_conflict)
START=$(python3 -c "import datetime as d, random; print((d.datetime.now(d.timezone.utc)+d.timedelta(days=10, hours=2*random.randrange(5000))).strftime('%Y-%m-%dT%H:00:00Z'))")
curl -s -X POST "$B/slots" -H "Authorization: Bearer $T1" -H 'Content-Type: application/json' \
     -d "{\"courseCode\":\"COMP 352\",\"location\":\"Library, room 5\",\"startTime\":\"$START\"}"; echo

step "15. student_a books s_demo_comp1, tutor_1 completes it (twice, same key)  -> 200, 200, credited once"
AID=$(curl -s -X POST "$B/slots/s_demo_comp1/appointments" -H "Authorization: Bearer $A" \
      -H "Idempotency-Key: comp-$RUN" | json '["appointmentId"]')
for i in 1 2; do
  curl -s -i -X POST "$B/appointments/$AID/complete" -H "Authorization: Bearer $T1" \
       -H "Idempotency-Key: done-$RUN" | grep -iE '^HTTP|idempotent'
done
curl -s "$B/users/me/credits" -H "Authorization: Bearer $T1"; echo

step "16. student_b cancels the math1 booking (>24h ahead)  -> 200, credit refunded, slot open v3"
MA=$(curl -s "$B/users/me/appointments" -H "Authorization: Bearer $SB" | python3 -c \
     "import sys,json; print(next(a['appointmentId'] for a in json.load(sys.stdin) if a['slotId']=='s_demo_math1' and a['status']=='confirmed'))")
curl -s -X DELETE "$B/appointments/$MA" -H "Authorization: Bearer $SB"; echo
curl -s "$B/slots/s_demo_math1"; echo
curl -s "$B/users/me/credits" -H "Authorization: Bearer $SB"; echo

printf '\nDone. Now run the race demo:  python test_concurrency.py %s\n' "$B"
