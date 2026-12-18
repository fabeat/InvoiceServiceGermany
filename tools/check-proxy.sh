#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
{
  cat examples/Caddyfile
  cat <<'STUB'

:8081 {
    @authorized {
        path /api/auth/caddy
        header X-Login synthetic
        not header Remote-Sub *
        not header X-UI-Proxy-Secret *
    }
    handle @authorized {
        header Remote-Sub subject-from-auth
        respond 200
    }
    respond 403
}

:8082 {
    @trusted {
        header Remote-Sub subject-from-auth
        header X-UI-Proxy-Secret proxy-test-only
        not header Cookie *
        not header X-API-Key *
    }
    respond @trusted "verified" 200
    respond 403
}
STUB
} | docker run --rm -i --network none \
    -e UI_HOST=:8080 -e TINYAUTH_UPSTREAM=127.0.0.1:8081 \
    -e INVOICE_UPSTREAM=127.0.0.1:8082 -e UI_PROXY_SECRET=proxy-test-only \
    caddy:2-alpine sh -eu -c '
    cat > /tmp/Caddyfile
    caddy fmt --overwrite /tmp/Caddyfile
    caddy start --config /tmp/Caddyfile
    fetch() {
        wget -qO- --header="Remote-Sub: forged" --header="X-UI-Proxy-Secret: forged" \
          --header="Cookie: test=only" --header="X-API-Key: forged" "$@"
    }
    url=http://127.0.0.1:8080
    test "$(fetch --header="X-Login: synthetic" "$url/ui/")" = verified
    if fetch "$url/ui/" 2>/tmp/denied; then exit 1; fi
    grep -q "403 Forbidden" /tmp/denied
    if fetch --header="X-Login: synthetic" "$url/v1/issuer" 2>/tmp/denied; then exit 1; fi
    grep -q "404 Not Found" /tmp/denied
    echo "PASS: proxy isolation"
    '
