#!/usr/bin/env bash
set -euo pipefail

# The uploaded release is immutable; secrets remain on the server.
release_dir="$(cd -- "$(dirname -- "$0")/.." && pwd)"
release_sha="${1:?Commit SHA required}"
[[ "$release_sha" =~ ^[0-9a-f]{40}$ ]] || exit 2
cd /opt/habittracker
exec 9>.deploy.lock
flock -n 9 || { echo 'Another deployment is running'; exit 1; }
test -f .env || { echo 'Create /opt/habittracker/.env first'; exit 1; }
export APP_IMAGE="habittracker:$release_sha"
export NGINX_IMAGE="habittracker-nginx:$release_sha"
compose=(docker compose --project-name habittracker --project-directory /opt/habittracker
    --env-file /opt/habittracker/.env -f "$release_dir/compose.yaml")
docker load --input "$release_dir/images.tar"
"${compose[@]}" config --quiet
"${compose[@]}" pull postgres redis
# Stop old consumers before applying migrations; volumes remain intact.
"${compose[@]}" stop nginx web worker beat telegram
"${compose[@]}" up -d --no-build --wait --wait-timeout 180
"${compose[@]}" exec -T nginx wget --quiet --spider http://127.0.0.1/health/
printf '%s\n' "$release_sha" > current-release
echo "Deployment completed: $release_sha"
