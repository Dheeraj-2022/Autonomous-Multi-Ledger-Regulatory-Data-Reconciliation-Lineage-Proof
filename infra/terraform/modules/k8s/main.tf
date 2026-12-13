# Module: k8s (managed Kubernetes cluster for services, Temporal workers and the workbench).
# Owner: the deployment layer (not yet scheduled); the cloud provider is chosen in its own ADR.
# Workloads are deployed with Helm (infra/helm), not from this module.
# L00 scope: the typed, validated interface only. No resources, no provider, never applied.
