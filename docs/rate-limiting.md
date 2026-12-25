# Rate limiting (anti-abuse)

AntLeads applies simple in-memory sliding-window limits in `apps/api/rate_limit.py`:

| Scope | Limit | Key |
| --- | --- | --- |
| `POST /api/v1/auth/login` | 20 attempts / 5 min | client IP |
| `POST /api/v1/auth/login` | 10 attempts / 5 min | normalized username |
| `/api/v1/leads*` | 120 requests / min | session user, hashed bearer token, or IP |
| `POST /api/v1/leads/import` | 10 requests / min (additional) | session user, hashed bearer token, or IP |
| `/api/v1/data/{import/preview,import/commit,export,export/preview}` | 10 requests / min combined | admin session user (IP fallback) |

Exceeded requests return `429` with a generic detail and a `Retry-After` header (seconds). A
successful login resets the username counter; invalid credentials and unknown users return the
same `401` message and count toward both limits.

## In-memory limitation

Counters are process-local and reset on restart. The current deployment runs a single Uvicorn
process, which makes this acceptable. Multiple workers or replicas would require a shared store
such as Redis.

## Client IP behind Traefik

`get_client_ip()` uses `request.client.host` and deliberately ignores `X-Forwarded-For` unless the
ASGI server is explicitly configured to trust its proxy. Behind Traefik, run Uvicorn with proxy
headers restricted to the Traefik IP/subnet so `request.client.host` is the real client IP:

```bash
uvicorn apps.api.main:app --host 0.0.0.0 --port 8000 \
  --proxy-headers --forwarded-allow-ips=172.18.0.0/16
```

Set the subnet to the actual Docker/Traefik network (not `*`). `docker-compose.example.yml` shows
the command using the `UVICORN_FORWARDED_ALLOW_IPS` interpolation variable; the production compose
file must be updated separately with the real proxy subnet. Without trusted proxy headers, all
clients behind Traefik may appear as the proxy IP and share one rate-limit bucket.
