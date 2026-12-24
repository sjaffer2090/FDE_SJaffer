# Deployment

| Target | Folder | Checked how |
| --- | --- | --- |
| Demo page, local only | [`compose.yaml`](../compose.yaml) | Started in CI and asked one question |
| Container image | [`agentcore/Dockerfile`](agentcore/Dockerfile) | Built and run in CI, read-only and as a normal user |
| AWS Bedrock AgentCore | [`agentcore/`](agentcore/README.md) | Entry point tested over HTTP |
| AWS around an existing EKS cluster | [`terraform/`](terraform) | `terraform validate` |
| Kubernetes | [`helm/`](helm/coldchain-agent) | `helm lint`, and rendered output checked against the Kubernetes schemas |
| Snowflake | [`snowflake/`](snowflake/README.md) | Reviewed against the documentation |
| Databricks | [`databricks/`](databricks/README.md) | Reviewed against the documentation |

None of these has been applied to a live account from this repo.

## AWS and Kubernetes

You need an EKS cluster with the Pod Identity add-on. These commands create billable resources.

```bash
cd deploy/terraform
terraform init
terraform apply -var cluster_name=my-cluster

# Put a random key in the empty secret. It stays out of the Terraform state.
aws secretsmanager put-secret-value --secret-id coldchain-agent/audit-key \
  --secret-string "$(openssl rand -hex 32)"
```

Copy that secret into the cluster as `coldchain-audit-key`, for example with External Secrets. Then push the image and install:

```bash
helm install analyst deploy/helm/coldchain-agent --namespace coldchain \
  --set image.repository=<repository> --set image.digest=<sha256:...> \
  --set agent.auditBucket=<bucket>
```

**Choices worth noting**

- Audit entries go to S3 before the answer is returned, and Object Lock stops anyone from changing them. If the write fails, the user gets an error, not an unlogged answer.
- The pod can add to the audit log but can't read or delete it.
- Terraform refuses a wildcard in the list of Bedrock models.
- The chart takes an image digest, not a tag, so what was tested is what runs.
- Object Lock means `terraform destroy` can't empty the audit bucket until the retention period ends. The default is 30 days.
