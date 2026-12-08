<#
Create a local kind cluster and run the whole app in it (docs/KUBERNETES.md).

  .\k8s\kind-up.ps1               # create the cluster, build and load the images, apply everything
  .\k8s\kind-up.ps1 -SkipBuild    # reuse images built earlier

Needs Docker Desktop (running), kind and kubectl. Uses host ports 80 and 443.
The app is then at http://app.localhost (API at http://api.localhost).
The Groq key is read from GROQ_API_KEY or the repo's .env and is never printed.
#>
param([switch]$SkipBuild, [string]$Cluster = "interview")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

function Invoke-Step([string]$What, [scriptblock]$Do) {
    Write-Host "==> $What"
    & $Do
    if ($LASTEXITCODE -ne 0) { throw "Failed: $What" }
}

function New-RandomSecret([int]$Bytes = 36) {
    $b = New-Object byte[] $Bytes
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    return ([Convert]::ToBase64String($b) -replace '[+/=]', 'x')
}

foreach ($tool in "docker", "kind", "kubectl") {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is not installed: see docs/KUBERNETES.md" }
}
docker info *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker is not running: start Docker Desktop first." }

if (-not ((kind get clusters) -contains $Cluster)) {
    Invoke-Step "Create kind cluster '$Cluster'" { kind create cluster --name $Cluster --config "$PSScriptRoot\kind-config.yaml" }
}
kubectl config use-context "kind-$Cluster" | Out-Null

if (-not $SkipBuild) {
    Invoke-Step "Build the API image" { docker build -f "$root\apps\api\Dockerfile" -t interview-api:local $root }
    Invoke-Step "Build the web image" {
        docker build -f "$root\apps\web\Dockerfile" --build-arg NEXT_PUBLIC_API_URL=http://api.localhost -t interview-web:local $root
    }
}
Invoke-Step "Load the images into the cluster" { kind load docker-image interview-api:local interview-web:local --name $Cluster }

Invoke-Step "Install ingress-nginx" {
    kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.12.1/deploy/static/provider/kind/deploy.yaml
}
Invoke-Step "Install metrics-server (for the autoscalers)" {
    kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.7.2/components.yaml
}
# kind's kubelets use self-signed certificates.
kubectl -n kube-system patch deployment metrics-server --type=json `
    -p '[{\"op\":\"add\",\"path\":\"/spec/template/spec/containers/0/args/-\",\"value\":\"--kubelet-insecure-tls\"}]' 2>$null | Out-Null

Invoke-Step "Create the namespace" { kubectl apply -f "$PSScriptRoot\base\namespace.yaml" }
$existing = kubectl -n interview get secret interview-secrets --ignore-not-found -o name
if (-not $existing) {
    $groq = $env:GROQ_API_KEY
    if (-not $groq -and (Test-Path "$root\.env")) {
        $line = Get-Content "$root\.env" | Where-Object { $_ -match '^\s*GROQ_API_KEY\s*=' } | Select-Object -First 1
        if ($line) { $groq = ($line -split '=', 2)[1].Trim().Trim('"') }
    }
    if (-not $groq) { Write-Warning "No GROQ_API_KEY found: the app starts, but interviews need a model key." }
    $pg = New-RandomSecret 18
    $file = New-TemporaryFile
    try {
        # An env file, not --from-literal, so no secret appears on a command line.
        @(
            "JWT_SECRET=$(New-RandomSecret 48)",
            "POSTGRES_PASSWORD=$pg",
            "DATABASE_URL=postgresql+asyncpg://interview:$pg@postgres:5432/interview",
            "GROQ_API_KEY=$groq"
        ) | Set-Content -Path $file -Encoding ascii
        Invoke-Step "Create the Secret (values not shown)" {
            kubectl -n interview create secret generic interview-secrets --from-env-file=$file | Out-Null
        }
    } finally { Remove-Item $file -Force }
}

Invoke-Step "Wait for ingress-nginx" {
    kubectl wait -n ingress-nginx --for=condition=ready pod --selector=app.kubernetes.io/component=controller --timeout=240s
}
Invoke-Step "Apply the app" { kubectl apply -k "$PSScriptRoot\base" }
foreach ($d in "statefulset/postgres", "deployment/redis", "deployment/api", "deployment/worker", "deployment/web") {
    Invoke-Step "Wait for $d" { kubectl -n interview rollout status $d --timeout=600s }
}
kubectl -n interview get pods,hpa
Write-Host ""
Write-Host "Ready: http://app.localhost (API: http://api.localhost/health)"
Write-Host "Watch autoscaling: kubectl -n interview get hpa -w"
