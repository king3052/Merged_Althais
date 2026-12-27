#!/usr/bin/env bash
# Build and deploy Althais to Cloud Run. Run from the repo folder in Google Cloud Shell:
#
#   PROJECT_ID=althais bash deploy/gcloud-deploy.sh           # builds and makes it live (Gemini, billing jobs on)
#   PROJECT_ID=althais TEST=1 bash deploy/gcloud-deploy.sh    # a test copy: no traffic, billing jobs off, 'candidate' URL
#   PROJECT_ID=althais TEST_SITE=1 bash deploy/gcloud-deploy.sh   # test.althais.com: its own service AND its own database
#                                                                 # (set up once with deploy/gcloud-test-setup.sh)
#
# Pushes to main deploy by themselves (deploy/cloudbuild-deploy.yaml, a Cloud Build trigger), so this is for by-hand
# deploys. PROMOTE=1 from before the cutover still works and means the same as the default.
#
# Exactly one instance, CPU always on: the app's billing jobs (end-of-day claim batch, Claim.MD responses every 5 minutes,
# ERAs hourly, reminders) run inside the web process, so there must always be one copy running and never two.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:?set PROJECT_ID}"
REGION="${REGION:-us-central1}"
if [ "${TEST_SITE:-0}" = "1" ]; then SERVICE="${SERVICE:-althais-test}"; else SERVICE="${SERVICE:-althais}"; fi
[ "${TEST_SITE:-0}" = "1" ] && [ "$SERVICE" = "althais" ] && { echo "TEST_SITE=1 must never deploy over the live service."; exit 1; }
SQL_INSTANCE="${SQL_INSTANCE:-althais-db}"
AI_PROVIDER="${AI_PROVIDER:-vertex}"            # Gemini on Vertex AI (covered by the Google BAA); groq only to compare
TAG="${TAG:-$(git rev-parse --short HEAD 2>/dev/null || date +%s)}"
IMAGE="${IMAGE:-${REGION}-docker.pkg.dev/${PROJECT_ID}/althais/app:${TAG}}"
SA="althais-run@${PROJECT_ID}.iam.gserviceaccount.com"
CONN="$(gcloud sql instances describe "$SQL_INSTANCE" --project "$PROJECT_ID" --format='value(connectionName)')"

[ "${SKIP_BUILD:-0}" = "1" ] || gcloud builds submit --project "$PROJECT_ID" --config deploy/cloudbuild.yaml --substitutions "_IMAGE=$IMAGE" .

# every setting loaded by gcloud-import-env.sh (label app=althais) becomes an environment variable of the same name
SECRETS="$(gcloud secrets list --project "$PROJECT_ID" --filter='labels.app=althais' --format='value(name)' | sed 's/.*/&=&:latest/' | paste -sd, -)"
[ -n "$SECRETS" ] || { echo "No settings in Secret Manager yet: run deploy/gcloud-import-env.sh first."; exit 1; }

URL="https://app.althais.com"
INSTANCES="--min-instances 1 --max-instances 1"
if [ "${TEST_SITE:-0}" = "1" ]; then
  # The test site's own database (DATABASE_URL_TEST), never the live one; the live DATABASE_URL is not passed at all.
  gcloud secrets describe DATABASE_URL_TEST --project "$PROJECT_ID" >/dev/null 2>&1 || { echo "No DATABASE_URL_TEST: run deploy/gcloud-test-setup.sh first."; exit 1; }
  SECRETS="$(echo "$SECRETS" | tr ',' '\n' | grep -v '^DATABASE_URL=' | paste -sd, -),DATABASE_URL=DATABASE_URL_TEST:latest"
  URL="https://test.althais.com"
  INSTANCES="--min-instances 0 --max-instances 1"     # sleeps when nobody's using it
fi

ENVS="COOKIE_SECURE=1,APP_URL=${URL},PUBLIC_BASE_URL=${URL},AI_PROVIDER=${AI_PROVIDER}"
ENVS+=",GOOGLE_CLOUD_PROJECT=${PROJECT_ID},VERTEX_LOCATION=${VERTEX_LOCATION:-us},DB_POOL_SIZE=10,DB_MAX_OVERFLOW=10"
# Google Cloud is the live site (since Nov 17, 2026): a deploy runs the billing jobs unless TEST=1 asks for a test copy.
[ "${TEST:-0}" = "1" ] && ENVS+=",JOBS_DISABLED=1"
[ "${TEST_SITE:-0}" = "1" ] && ENVS+=",JOBS_DISABLED=1,TEST_SITE=1"     # no billing jobs; every clinic in test mode; banner
# The live site's demo clinics are in test mode: sandbox only, synthetic data only. The list lives in Secret Manager when there is a
# secret by that name (Cloud Run refuses the same setting as both a secret and plain text); otherwise it's set here.
DEMOS="Althais Demo Clinic|Althais Demo Clinic 2"
if [ "${TEST_SITE:-0}" != "1" ] && [[ ",$SECRETS" == *,BILLING_SANDBOX_ORGS=* ]]; then
  [[ "${EXTRA_ENV:-}" == *BILLING_SANDBOX_ORGS=* ]] && { echo "BILLING_SANDBOX_ORGS is a secret: add a new version of it instead of using EXTRA_ENV."; exit 1; }
  HAVE="$(gcloud secrets versions access latest --secret BILLING_SANDBOX_ORGS --project "$PROJECT_ID" 2>/dev/null || true)"
  [[ "|$HAVE|" == *"|Althais Demo Clinic|"* && "|$HAVE|" == *"|Althais Demo Clinic 2|"* ]] || echo "WARNING: the secret BILLING_SANDBOX_ORGS doesn't list both demo clinics ($DEMOS), or couldn't be read. They won't be in test mode."
elif [ "${TEST_SITE:-0}" != "1" ] && [[ "${EXTRA_ENV:-}" != *BILLING_SANDBOX_ORGS=* ]]; then
  ENVS+=",BILLING_SANDBOX_ORGS=${BILLING_SANDBOX_ORGS:-$DEMOS}"
fi
[ -n "${EXTRA_ENV:-}" ] && ENVS+=",${EXTRA_ENV}"    # e.g. EXTRA_ENV="BILLING_SANDBOX_ORGS=TEST CLINIC,RECORDS_NETWORK=mock"

gcloud run deploy "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --image "$IMAGE" \
  --service-account "$SA" --add-cloudsql-instances "$CONN" \
  $INSTANCES --no-cpu-throttling --cpu 1 --memory 2Gi --concurrency 80 --timeout 300 \
  --allow-unauthenticated --ingress all --execution-environment gen2 \
  --set-secrets "$SECRETS" --set-env-vars "$ENVS" \
  --startup-probe "httpGet.path=/api/health,initialDelaySeconds=5,periodSeconds=5,failureThreshold=24" \
  $( [ "${TEST:-0}" = "1" ] && echo "--no-traffic --tag candidate" )

echo
if [ "${TEST_SITE:-0}" = "1" ]; then
  echo "Test site: https://test.althais.com (also $(gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format='value(status.url)')). The live site is unchanged."
elif [ "${TEST:-0}" != "1" ]; then
  echo "Live: $(gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format='value(status.url)')"
else
  echo "Test copy deployed with no traffic and billing jobs off: open the 'candidate' URL above. The live site is unchanged."
fi

# Is every clinic's data kept apart on this database? (tenancy.py) If not, real clinics are locked and /admin says why.
if [ "${TEST:-0}" != "1" ]; then
  HEALTH="$(curl -fsS --max-time 60 "$(gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format='value(status.url)')/api/health" || true)"
  case "$HEALTH" in
    *'"clinics_separate":true'*) echo "Clinic separation: ON (checked on the live database)." ;;
    *) echo; echo "!!! CLINIC SEPARATION IS NOT CONFIRMED. Real clinics are locked until it is. Open /admin to see why. Health said: ${HEALTH:-no answer}" ;;
  esac
fi
