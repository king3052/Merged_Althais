#!/usr/bin/env bash
# Make the key Althais signs its Oracle Health (Bulk Data) sign-ins with, and store it in Secret Manager.
#
#   bash deploy/oracle-signing-key.sh            # in Cloud Shell, in the project the app runs in
#
# The private key goes straight into Secret Manager as ORACLE_JWT_PRIVATE_KEY (label app=althais, so every deploy passes
# it to the app) and is never printed or left on disk. Oracle only ever sees the public half, which the app publishes at
# https://app.althais.com/api/integrations/oracle/jwks.json once it has the secret.
# Running it again does NOT replace an existing key (that would break sign-in until Oracle re-reads the public key);
# pass --rotate to add a new version on purpose.
set -euo pipefail
PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
NAME=ORACLE_JWT_PRIVATE_KEY
ROTATE=0; [ "${1:-}" = "--rotate" ] && ROTATE=1

if gcloud secrets describe "$NAME" --project "$PROJECT_ID" >/dev/null 2>&1 && [ "$ROTATE" = 0 ]; then
  echo "$NAME already exists in $PROJECT_ID. Nothing changed. (Use --rotate to replace it on purpose.)"
  exit 0
fi

DIR="$(mktemp -d)"; trap 'rm -rf "$DIR"' EXIT; chmod 700 "$DIR"
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$DIR/key.pem" 2>/dev/null
if gcloud secrets describe "$NAME" --project "$PROJECT_ID" >/dev/null 2>&1; then
  gcloud secrets versions add "$NAME" --project "$PROJECT_ID" --data-file="$DIR/key.pem" >/dev/null
  echo "Added a new version of $NAME (rotation)."
else
  gcloud secrets create "$NAME" --project "$PROJECT_ID" --replication-policy=automatic --labels=app=althais --data-file="$DIR/key.pem" >/dev/null
  echo "Created $NAME."
fi
echo "Public key fingerprint (safe to share): $(openssl pkey -in "$DIR/key.pem" -pubout 2>/dev/null | openssl sha256 | awk '{print $2}' | cut -c1-16)"
echo "Next: restart or redeploy the app so it loads the key, then check https://app.althais.com/api/integrations/oracle/jwks.json"
