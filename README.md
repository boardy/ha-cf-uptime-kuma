# CF Access Header Forward Proxy

Small HTTP forward proxy (reverse proxy) that:

- Listens on a port.
- Forwards the incoming request path + query string to a fixed upstream domain.
- Injects Cloudflare Access headers from environment variables.
- Streams the upstream response back unchanged (no `Location` rewriting).

## Environment variables

- `UPSTREAM_BASE_URL` (required for proxying)
- `CF_ACCESS_CLIENT_ID` (required for proxying)
- `CF_ACCESS_CLIENT_SECRET` (required for proxying)
- `LISTEN_PORT` (default: `8080`)
- `HTTP_TIMEOUT` (default: `30` seconds)

If any required proxy env var is missing, proxied requests return:

```json
{"error":"missing_required_env","missing":["..."]}
```

`GET /healthz` always returns `200`.

## Build and run

```bash
docker build -t cf-access-proxy .

docker run --rm -p 8080:8080 \
  -e UPSTREAM_BASE_URL="https://httpbin.org" \
  -e CF_ACCESS_CLIENT_ID="your-id" \
  -e CF_ACCESS_CLIENT_SECRET="your-secret" \
  cf-access-proxy
```

Test (httpbin will echo headers):

```bash
curl -sS http://localhost:8080/anything | jq .headers
```
