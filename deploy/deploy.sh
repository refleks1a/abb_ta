#!/usr/bin/env bash
# Build the three images and create or update the services, the job and their rights.
. "$(dirname "$0")/common.sh"
need OPENAI_API_KEY APP_FIREBASE_PROJECT_ID APP_FIREBASE_API_KEY APP_FIREBASE_AUTH_DOMAIN \
  APP_FIREBASE_APP_ID APP_OPERATOR_IDS

[ -z "$(git status --porcelain)" ] || { echo "Commit first: an image is named after its commit." >&2; exit 1; }
tag=$(git rev-parse --short HEAD)
images="$REGION-docker.pkg.dev/$PROJECT/abb"
account() { echo "$1@$PROJECT.iam.gserviceaccount.com"; }

echo "== APIs, image store, service accounts, secrets"
g services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
g artifacts repositories describe abb --location "$REGION" >/dev/null 2>&1 ||
  g artifacts repositories create abb --location "$REGION" --repository-format docker
# Only the last two versions are kept: the free allowance for images is half a gigabyte.
g artifacts repositories set-cleanup-policies abb --location "$REGION" \
  --policy deploy/image-cleanup.json --no-dry-run >/dev/null
for name in abb-api abb-rag abb-refresh; do
  g iam service-accounts describe "$(account $name)" >/dev/null 2>&1 ||
    g iam service-accounts create "$name"
done
printf %s "$OPENAI_API_KEY" | put_secret abb-openai-key
may_read() { # SECRET ACCOUNT
  g secrets add-iam-policy-binding "$1" --member "serviceAccount:$(account "$2")" \
    --role roles/secretmanager.secretAccessor >/dev/null
}
may_read abb-openai-key abb-rag
may_read abb-rag-database-url abb-rag
may_read abb-app-database-url abb-api

echo "== Images $tag"
gcloud auth configure-docker "$REGION-docker.pkg.dev" --quiet >/dev/null 2>&1
build() { docker buildx build --platform linux/amd64 --provenance=false -f "$2" -t "$images/$1:$tag" --push .; }
build abb-rag services/rag/Dockerfile
build abb-api services/api/Dockerfile
build abb-refresh scraper/Dockerfile

echo "== abb-rag, private"
g run deploy abb-rag --region "$REGION" --image "$images/abb-rag:$tag" \
  --service-account "$(account abb-rag)" --no-allow-unauthenticated --port 8001 \
  --cpu 1 --memory 1Gi --no-cpu-throttling --cpu-boost --min-instances 0 --max-instances 1 \
  --concurrency 80 --timeout 600 \
  --set-secrets "OPENAI_API_KEY=abb-openai-key:latest,RAG_DATABASE_URL=abb-rag-database-url:latest" \
  --set-env-vars "RAG_KEEP_SNAPSHOTS=2,RAG_REFRESH_JOB=projects/$PROJECT/locations/$REGION/jobs/abb-refresh"
rag_url=$(g run services describe abb-rag --region "$REGION" --format 'value(status.url)')

echo "== abb-refresh, a job"
g run jobs deploy abb-refresh --region "$REGION" --image "$images/abb-refresh:$tag" \
  --service-account "$(account abb-refresh)" --cpu 1 --memory 1Gi \
  --max-retries 0 --task-timeout 3h \
  --set-env-vars "REFRESH_RAG_URL=$rag_url,REFRESH_ONCE=1,REFRESH_IDENTITY=1"

echo "== abb-api, public"
# ^@^ makes @ the separator: operator IDs are separated by commas.
g run deploy abb-api --region "$REGION" --image "$images/abb-api:$tag" \
  --service-account "$(account abb-api)" --allow-unauthenticated --port 8000 \
  --cpu 1 --memory 512Mi --cpu-boost --min-instances 0 --max-instances 2 \
  --concurrency 80 --timeout 600 \
  --set-secrets "APP_DATABASE_URL=abb-app-database-url:latest" \
  --set-env-vars "^@^APP_RAG_URL=$rag_url@APP_RAG_IDENTITY=1@APP_RAG_TIMEOUT_SECONDS=60@APP_TRUSTED_PROXIES=1@APP_FIREBASE_PROJECT_ID=$APP_FIREBASE_PROJECT_ID@APP_FIREBASE_API_KEY=$APP_FIREBASE_API_KEY@APP_FIREBASE_AUTH_DOMAIN=$APP_FIREBASE_AUTH_DOMAIN@APP_FIREBASE_APP_ID=$APP_FIREBASE_APP_ID@APP_OPERATOR_IDS=$APP_OPERATOR_IDS@APP_QUESTIONS_PER_HOUR_ADDRESS=${QUESTIONS_PER_HOUR_ADDRESS:-60}@APP_QUESTIONS_PER_DAY_PERSON=${QUESTIONS_PER_DAY_PERSON:-100}@APP_QUESTIONS_PER_DAY_TOTAL=${QUESTIONS_PER_DAY_TOTAL:-1000}@APP_FILES_PER_HOUR_ADDRESS=${FILES_PER_HOUR_ADDRESS:-20}"

echo "== Who may call whom"
for caller in abb-api abb-refresh; do
  g run services add-iam-policy-binding abb-rag --region "$REGION" \
    --member "serviceAccount:$(account $caller)" --role roles/run.invoker >/dev/null
done
g run jobs add-iam-policy-binding abb-refresh --region "$REGION" \
  --member "serviceAccount:$(account abb-rag)" --role roles/run.invoker >/dev/null

app_url=$(g run services describe abb-api --region "$REGION" --format 'value(status.url)')
echo
echo "The app: $app_url"
echo "Allow ${app_url#https://} in Firebase: Authentication > Settings > Authorized domains"
