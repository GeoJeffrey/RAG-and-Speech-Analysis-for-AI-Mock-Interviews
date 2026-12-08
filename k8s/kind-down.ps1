<#
Delete the local kind cluster made by kind-up.ps1, with everything in it (database included).
  .\k8s\kind-down.ps1
#>
param([string]$Cluster = "interview")
$ErrorActionPreference = "Stop"
if (-not (Get-Command kind -ErrorAction SilentlyContinue)) { throw "kind is not installed." }
if ((kind get clusters) -contains $Cluster) {
    kind delete cluster --name $Cluster
} else {
    Write-Host "No kind cluster named '$Cluster'."
}
