#!/usr/bin/env bash
# Builds the server container and proves what docs/specs/M44S1.md promises, with
# an empty database and no secret. It removes everything it made.
#   just container-check
set -euo pipefail
cd "$(dirname "$0")/../.."

project=darkwire-check
unset BUFFER_API_KEY NEYNAR_API_KEY NEYNAR_SIGNER_UUID SITE_GITHUB_TOKEN TELEGRAM_BOT_TOKEN \
    AUTONOMEDIA_SAFE_MODE AUTONOMEDIA_LLM PUBLISH_ENABLED
compose() { docker compose --env-file /dev/null -p "$project" -f compose.yaml "$@"; }
cleanup() { compose down --volumes --rmi local --timeout 10 >/dev/null 2>&1 || true; }
trap cleanup EXIT

ok() { echo "ok    $1"; }
die() {
    echo "FAIL  $1" >&2
    compose logs --tail 20 darkwire >&2 || true
    exit 1
}
same() { [ "$2" = "$3" ] || die "$1: expected '$3', got '$2'"; ok "$1"; }
inside() { compose exec -T darkwire "$@"; }
healthy() {
    for _ in $(seq 60); do
        inside python -m autonomedia.web.ping 2>/dev/null && return
        sleep 0.5
    done
    die "the app did not become healthy"
}
# Ask the dashboard as an SSH tunnel would: as root, from outside, on the socket.
ask() {
    docker run --rm -i --user 0 --network none -v "${project}_socket:/s" \
        --entrypoint python "$image" - "$1" <<'PY'
import http.client, json, socket, sys
c = http.client.HTTPConnection("127.0.0.1:8000")
c.sock = socket.socket(socket.AF_UNIX)
c.sock.connect("/s/darkwire.sock")
c.request("GET", "/api/rail")
data = json.loads(c.getresponse().read())
for part in sys.argv[1].split("."):
    data = data[part]
print(data)
PY
}

cleanup
compose up --build --detach --quiet-pull
image=$(compose images --format json | python3 -c '
import json, sys
found = json.load(sys.stdin)
print((found[0] if isinstance(found, list) else found)["ID"])')
healthy
ok "starts healthy, with no browser and no secret"

id=$(compose ps --quiet darkwire)
look() { docker inspect "$id" --format "$1"; }
same "no port is published" "$(look '{{json .HostConfig.PortBindings}}')" "{}"
same "program files are read-only" "$(look '{{.HostConfig.ReadonlyRootfs}}')" true
same "no special rights" "$(look '{{json .HostConfig.CapDrop}}')" '["ALL"]'
same "its own user" "$(inside id -u)" 10001
same "nothing listens on the network" "$(inside python -c '
import pathlib
rows = [r.split() for f in ("tcp", "tcp6")
        for r in pathlib.Path("/proc/net", f).read_text().splitlines()[1:]]
# 0A is LISTEN; 127.0.0.11 is the name server Docker puts into every container.
print(sum(r[3] == "0A" and not r[1].startswith("0B00007F") for r in rows))')" 0
same "a neighbour on its own network finds it and is refused" "$(docker run --rm \
    --network "${project}_out" --entrypoint python "$image" -c '
import socket
address = socket.gethostbyname("darkwire")
try:
    socket.create_connection((address, 8000), 3)
    print("reached")
except ConnectionRefusedError:
    print("refused")')" refused
same "no .env, database or token in the image" "$(docker run --rm --user 0 \
    --network none --entrypoint sh "$image" -c \
    "find /app /home /root /tmp \( -name .env -o -name '*.db' -o -name '*.pem' -o -path '*api_tokens*' \) -not -path '*/site-packages/*' | wc -l | tr -d ' '")" 0
same "its files are private" "$(inside sh -c \
    'find runtime storage \( -perm -g+r -o -perm -o+r \) ! -type s | wc -l | tr -d " "')" 0

same "it knows its place" "$(ask place)" server
same "nothing can be published at first" "$(ask safe_mode)" True
inside env AUTONOMEDIA_PLACE=elsewhere autonomedia-ideas settings set scheduler_mode live >/dev/null
sleep 3 # the running app reads another process's change within two seconds
same "a copy that was live elsewhere rehearses here" "$(ask mode.value)" dry
compose restart --timeout 10 darkwire >/dev/null 2>&1
healthy
same "also after a restart" "$(ask mode.source)" other_place

if compose run --rm --no-deps -T darkwire autonomedia >/dev/null 2>&1; then
    die "a second copy started on the same data"
fi
ok "a second copy on the same data refuses to start"

inside autonomedia-ideas settings set timezone Asia/Tokyo >/dev/null
saved=$(inside autonomedia-ideas backup create | tail -1 | tr -d '\r')
inside autonomedia-ideas settings set timezone Europe/Paris >/dev/null
compose stop --timeout 20 darkwire >/dev/null 2>&1
same "it stops cleanly" "$(look '{{.State.ExitCode}}')" 0
compose run --rm --no-deps -T darkwire autonomedia-ideas backup restore "$saved" >/dev/null
compose up --detach --force-recreate >/dev/null 2>&1
healthy
same "a backup restores into a new container" \
    "$(inside autonomedia-ideas settings get timezone | awk '{print $2}')" '"Asia/Tokyo"'
echo "memory: $(docker stats --no-stream --format '{{.MemUsage}}' "$(compose ps --quiet darkwire)")"
echo "image:  $(docker image inspect "$image" --format '{{.Size}}' | awk '{print int($1/1e6) " MB"}')"
