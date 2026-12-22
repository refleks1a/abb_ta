# Shared by the deployment scripts: settings, and secrets that never appear in a command line.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

[ -f deploy/.env.deploy ] || { echo "Copy deploy/settings.example to deploy/.env.deploy first." >&2; exit 1; }
set -a
[ -f .env ] && . ./.env
. deploy/.env.deploy
set +a

need() { for name in "$@"; do [ -n "${!name:-}" ] || { echo "$name is not set." >&2; exit 1; }; done; }
need PROJECT REGION

g() { gcloud --project "$PROJECT" --quiet "$@"; }

# put_secret NAME: stores standard input as the newest version, unless it is already that.
put_secret() {
  local value; value=$(cat)
  g secrets describe "$1" >/dev/null 2>&1 || g secrets create "$1" --replication-policy=automatic
  if [ "$(g secrets versions access latest --secret "$1" 2>/dev/null || true)" != "$value" ]; then
    printf %s "$value" | g secrets versions add "$1" --data-file=- >/dev/null
    echo "secret $1: new version"
  fi
}
