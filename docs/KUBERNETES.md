# Kubernetes (local kind cluster, with autoscaling)

`k8s/` runs the whole app on Kubernetes: the API, the background workers, the web app,
Postgres with pgvector and Redis, behind an ingress, with HorizontalPodAutoscalers for the
API and the workers. `k8s/kind-up.ps1` builds everything on a local
[kind](https://kind.sigs.k8s.io/) cluster in one command.

## Layout

```text
                         browser
                            │
              http://app.localhost   http://api.localhost
                            │
                ┌───────────▼────────────┐
                │ Ingress (ingress-nginx)│   WebSocket timeouts 1 h, uploads up to 20 MB
                └─────┬─────────────┬────┘
                      │             │
             ┌────────▼───┐   ┌─────▼──────────────┐  HPA: 1-5 pods, CPU 70%
             │ web (Next) │   │ api (FastAPI)  x N │◄──────────────┐
             │ Deployment │   │ Deployment         │               │
             └────────────┘   └──┬──────┬──────┬───┘        metrics-server
                                 │      │      │                   │
                     jobs (arq)  │      │      │ files             │
                       ┌─────────▼┐     │   ┌──▼────────────┐      │
                       │ redis    │     │   │ PVC "storage" │      │
                       └────┬─────┘     │   └──▲────────────┘      │
                            │           │      │                   │
                    ┌───────▼───────────┴──────┴──┐  HPA: 1-5 pods │
                    │ worker (arq)  x N           │◄───────────────┘
                    │ Deployment                  │
                    └──────────────┬──────────────┘
                                   │ SQL
                         ┌─────────▼──────────┐
                         │ postgres + pgvector│  StatefulSet, 2 Gi volume
                         └────────────────────┘
        all model calls ──► Groq (no Ollama in the cluster; retrieval uses keyword search)
```

| File (`k8s/base/`) | What |
|---|---|
| `namespace.yaml` | the `interview` namespace |
| `configmap.yaml` | settings that are not secret: Redis address, Groq models per role, optional features off |
| `../secret.template.yaml` | the Secret's shape, with no values (not applied by kustomize) |
| `postgres.yaml` | StatefulSet `pgvector/pgvector:pg16` with a 2 Gi volume, and its Service |
| `redis.yaml` | Redis for the job queue, and its Service |
| `storage.yaml` | the volume for uploaded documents and recordings, shared by API and workers |
| `api.yaml` | the API: waits for Postgres, runs `alembic upgrade head`, then uvicorn; probes on `/health` |
| `worker.yaml` | the arq workers (ingestion, scoring, reports, optional jobs) |
| `web.yaml` | the Next.js app |
| `ingress.yaml` | `app.localhost` → web, `api.localhost` → API |
| `hpa.yaml` | autoscalers for `api` and `worker`: min 1, max 5, at 70% of requested CPU |
| `kustomization.yaml` | ties them together: `kubectl apply -k k8s/base` |

The API image is `apps/api/Dockerfile` (also used by the workers); the web image is the new
`apps/web/Dockerfile`, which bakes in `NEXT_PUBLIC_API_URL` at build time.

## Run it locally

Needs Docker Desktop (running), [kind](https://kind.sigs.k8s.io/docs/user/quick-start/#installation)
(`winget install Kubernetes.kind`) and kubectl (comes with Docker Desktop). Uses host ports 80
and 443. Run from the repo root in PowerShell:

```powershell
.\k8s\kind-up.ps1            # about 10 minutes the first time (image builds)
# open http://app.localhost
kubectl -n interview get pods,hpa
.\k8s\kind-down.ps1          # delete the cluster and everything in it
```

`kind-up.ps1` creates the cluster, builds both images and loads them into kind, installs
ingress-nginx and metrics-server, creates the `interview-secrets` Secret (random JWT secret
and database password; `GROQ_API_KEY` from your environment or `.env`, written through a
temporary file so it never appears on a command line or on screen), applies `k8s/base` and
waits for every rollout. `-SkipBuild` reuses images built earlier.

## Watch it scale

```powershell
kubectl -n interview get hpa -w
# in another window: load on the API, e.g. the k6 test (load/k6_interview.js) against http://api.localhost
```

When the API pods' average CPU passes 70% of their request (250m), the autoscaler adds pods,
up to 5; it removes them again after 2 minutes below target (5 for workers, which finish
their jobs first). The workers scale on CPU too. Queue length would be a better signal for
workers, but it needs KEDA or a custom metrics adapter.

## What was tested

- **In CI, on a real cluster** (`.github/workflows/k8s.yml`, runs whenever `k8s/` or the
  Dockerfiles change): kubeconform in strict mode against the Kubernetes 1.31 schemas; a kind
  cluster; both images built and loaded; a server-side dry run; ingress-nginx and
  metrics-server; the full deployment, waiting for every rollout; `/health` and a sign-up
  through the ingress; the web page through the ingress; and the autoscalers reading CPU
  metrics.
- **On this laptop:** kubeconform (15 resources valid) and a PowerShell parse of both
  scripts. `kind-up.ps1` itself has **not** been run here: Docker was not running and kind
  is not installed, and building images during participant interviews would have competed
  for the machine. The CI job runs the same steps in bash.
- **Not tested:** scaling under real load (the HPA reading metrics is checked, pods being
  added is not), a multi-node cluster, and an interview with a real model key inside the
  cluster.

## Limits

- **Single node.** The storage volume is ReadWriteOnce, which works on one node (kind). On
  several nodes, use a ReadWriteMany storage class or object storage for files.
- **Groq only.** There is no GPU in the cluster, so every model role uses Groq; spoken
  answers are transcribed on the CPU with Whisper `base.en`.
- **Postgres** is a single pod with a volume, without backups: use a managed database for
  anything real.
- The images are tagged `:local` and loaded straight into kind; a real cluster needs a
  registry and image tags per release.
