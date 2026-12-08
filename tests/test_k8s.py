"""Kubernetes manifests (k8s/): what the brief asks for, checked without a cluster.
The real deployment on kind runs in .github/workflows/k8s.yml."""
from pathlib import Path

import yaml

K8S = Path(__file__).resolve().parents[1] / "k8s"


def docs():
    out = []
    for path in sorted((K8S / "base").glob("*.yaml")):
        if path.name != "kustomization.yaml":
            out += [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d]
    return out


def by_kind(kind):
    return {d["metadata"]["name"]: d for d in docs() if d["kind"] == kind}


def test_kustomization_lists_every_manifest_but_not_the_secret_template():
    k = yaml.safe_load((K8S / "base" / "kustomization.yaml").read_text(encoding="utf-8"))
    files = {p.name for p in (K8S / "base").glob("*.yaml")} - {"kustomization.yaml"}
    assert set(k["resources"]) == files
    assert not any(d["kind"] == "Secret" for d in docs())


def test_every_service_the_brief_names_is_there():
    assert set(by_kind("Deployment")) == {"api", "worker", "web", "redis"}
    assert set(by_kind("StatefulSet")) == {"postgres"}
    assert {"api", "web", "postgres", "redis"} <= set(by_kind("Service"))
    assert by_kind("ConfigMap") and by_kind("Ingress")


def test_autoscalers_for_api_and_workers_on_cpu_1_to_5():
    hpa = by_kind("HorizontalPodAutoscaler")
    assert set(hpa) == {"api", "worker"}
    for name, h in hpa.items():
        spec = h["spec"]
        assert spec["scaleTargetRef"]["name"] == name
        assert (spec["minReplicas"], spec["maxReplicas"]) == (1, 5)
        assert spec["metrics"][0]["resource"]["name"] == "cpu"


def test_every_container_requests_cpu_so_the_hpa_can_work():
    for kind in ("Deployment", "StatefulSet"):
        for d in by_kind(kind).values():
            for c in d["spec"]["template"]["spec"]["containers"]:
                assert c["resources"]["requests"]["cpu"], (d["metadata"]["name"], c["name"])
                assert c["resources"]["limits"]["memory"]


def test_secrets_only_come_from_the_secret_and_the_template_has_no_values():
    config = by_kind("ConfigMap")["interview-config"]["data"]
    assert not any(k in config for k in ("JWT_SECRET", "GROQ_API_KEY", "DATABASE_URL", "POSTGRES_PASSWORD"))
    assert config["CODING_ROUND"] == "0" and config["VOICE_EMOTION"] == "0"
    template = yaml.safe_load((K8S / "secret.template.yaml").read_text(encoding="utf-8"))
    assert all(v.startswith("<") or "<" in v for v in template["stringData"].values())


def test_api_waits_for_the_database_and_migrates_first():
    init = [c["name"] for c in by_kind("Deployment")["api"]["spec"]["template"]["spec"]["initContainers"]]
    assert init == ["wait-for-db", "migrate"]


def test_scripts_exist():
    up = (K8S / "kind-up.ps1").read_text(encoding="utf-8")
    assert "kind create cluster" in up and "kind load docker-image" in up and "apply -k" in up
    assert "--from-env-file" in up            # the key never goes on a command line
    assert "kind delete cluster" in (K8S / "kind-down.ps1").read_text(encoding="utf-8")
