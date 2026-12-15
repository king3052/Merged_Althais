#!/usr/bin/env bash
# One-time: the test site, test.althais.com. Run in Google Cloud Shell from the repo folder:
#
#   PROJECT_ID=althais bash deploy/gcloud-test-setup.sh
#
# Makes, without touching the live app or its data:
#   1. a separate database "althais_test" on the same Cloud SQL instance (empty; the app creates its tables on start),
#   2. the setting DATABASE_URL_TEST pointing at it (not labelled app=althais, so the live app never receives it),
#   3. the Cloud Build trigger "althais-test": every push to "mvp" or "test/..." deploys to the service althais-test,
#   4. the domain test.althais.com on that service (it prints the DNS record to add).
# After this, pushing "mvp" updates test.althais.com. Pushing main still updates app.althais.com, as before.
set -euo pipefail
PROJECT_ID="${PROJECT_ID:?set PROJECT_ID}"
REGION="${REGION:-us-central1}"
SQL_INSTANCE="${SQL_INSTANCE:-althais-db}"
TEST_DB="${TEST_DB:-althais_test}"
DOMAIN="${DOMAIN:-test.althais.com}"
NUM="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
BUILDER="$NUM-compute@developer.gserviceaccount.com"
RUNTIME="althais-run@${PROJECT_ID}.iam.gserviceaccount.com"

echo "== 1. Database $TEST_DB (separate from the live one)"
if gcloud sql databases describe "$TEST_DB" --instance "$SQL_INSTANCE" --project "$PROJECT_ID" >/dev/null 2>&1; then
  echo "Already there."
else
  gcloud sql databases create "$TEST_DB" --instance "$SQL_INSTANCE" --project "$PROJECT_ID"
fi

echo "== 2. Setting DATABASE_URL_TEST"
LIVE_URL="$(gcloud secrets versions access latest --secret=DATABASE_URL --project "$PROJECT_ID")"
LIVE_DB="$(echo "$LIVE_URL" | sed -E 's#^[^@]+@/([^?]+).*#\1#')"
[ -n "$LIVE_DB" ] && [ "$LIVE_DB" != "$LIVE_URL" ] || { echo "Couldn't read the database name from DATABASE_URL; stopping."; exit 1; }
[ "$LIVE_DB" != "$TEST_DB" ] || { echo "The test database can't have the live database's name; stopping."; exit 1; }
TEST_URL="$(echo "$LIVE_URL" | sed -E "s#^([^@]+@/)[^?]+#\1${TEST_DB}#")"
if gcloud secrets describe DATABASE_URL_TEST --project "$PROJECT_ID" >/dev/null 2>&1; then
  echo "Already there."
else
  printf '%s' "$TEST_URL" | gcloud secrets create DATABASE_URL_TEST --project "$PROJECT_ID" --replication-policy=automatic --data-file=-
fi
gcloud secrets add-iam-policy-binding DATABASE_URL_TEST --project "$PROJECT_ID" \
  --member="serviceAccount:$RUNTIME" --role=roles/secretmanager.secretAccessor >/dev/null
echo "Test site database: $LIVE_DB -> $TEST_DB (same instance, separate data)."

echo "== 3. Trigger: pushes to mvp or test/... deploy test.althais.com"
if gcloud builds triggers describe althais-test --project "$PROJECT_ID" --region "$REGION" >/dev/null 2>&1; then
  echo "Trigger althais-test already exists."
else
  CONN="$(basename "$(gcloud builds connections list --project "$PROJECT_ID" --region "$REGION" --format='value(name)' | head -1)")"
  NAME="$(basename "$(gcloud builds repositories list --connection="$CONN" --project "$PROJECT_ID" --region "$REGION" --format='value(name)' | head -1)")"
  REPO="projects/$PROJECT_ID/locations/$REGION/connections/$CONN/repositories/$NAME"
  gcloud builds triggers create github --project "$PROJECT_ID" --region "$REGION" --name althais-test \
    --repository="$REPO" --branch-pattern='^(mvp|test/.+)$' --build-config=deploy/cloudbuild-test.yaml \
    --service-account="projects/$PROJECT_ID/serviceAccounts/$BUILDER"
fi

echo "== 4. First deploy (so the domain has a service to point at)"
TEST_SITE=1 PROJECT_ID="$PROJECT_ID" bash deploy/gcloud-deploy.sh

echo "== 5. Domain $DOMAIN"
if ! gcloud beta run domain-mappings describe --domain "$DOMAIN" --project "$PROJECT_ID" --region "$REGION" >/dev/null 2>&1; then
  gcloud beta run domain-mappings create --service althais-test --domain "$DOMAIN" --project "$PROJECT_ID" --region "$REGION"
fi
echo
echo "Add this DNS record where althais.com's DNS lives (the same place app.althais.com was added):"
gcloud beta run domain-mappings describe --domain "$DOMAIN" --project "$PROJECT_ID" --region "$REGION" \
  --format='table(status.resourceRecords[].type,status.resourceRecords[].name,status.resourceRecords[].rrdata)'
echo "The certificate follows by itself, usually within 15-60 minutes of the record. Until then, use the run.app URL above."
