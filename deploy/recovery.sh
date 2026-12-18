#!/usr/bin/env bash
# Restore into a separate, empty database on the disposable CI cluster.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${COMPOSE_PROJECT_NAME:-}" == relayci ]]
backup=$(mktemp)
trap 'rm -f "$backup"' EXIT
docker compose exec -T db pg_dump -U relay -Fc relay > "$backup"
docker compose exec -T db createdb -U relay restore_check
docker compose exec -T db pg_restore --exit-on-error --no-owner -U relay -d restore_check < "$backup"
query="SELECT count(*), count(DISTINCT event), (SELECT count(*) FROM events), (SELECT count(*) FROM history) FROM orders"
original=$(docker compose exec -T db psql -U relay -d relay -Atc "$query")
restored=$(docker compose exec -T db psql -U relay -d restore_check -Atc "$query")
[[ "$restored" == "$original" && "$restored" == "62|62|62|"* ]]
test "$(docker compose exec -T db psql -U relay -d restore_check -Atc "SELECT count(*) FROM jobs JOIN usage_month USING(team) WHERE used=1")" = 1
echo "Restore verified. Orders, unique IDs, events and history rows: $restored"
