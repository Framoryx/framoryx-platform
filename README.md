# framoryx-platform

Plataforma de infraestrutura e implantação do Framoryx.

O chart Helm compartilhado em `charts/workload` gera os recursos Kubernetes a partir do `deploy/config.yaml` mantido por cada aplicação. Os exemplos são genéricos; a descoberta dos repositórios ocorre por convenção GitHub, sem catálogo fixo de serviços.

- [Organização e decisões](docs/arquitetura.md)
- [Uso do chart e contrato de configuração](docs/helm.md)
- [Descoberta, permissões e bootstrap GitOps](gitops/README.md)

EKS, um cluster inicial mínimo e Amazon MQ com RabbitMQ foram escolhidos para a infraestrutura. Terraform, publicação OCI/ECR, instalação do cluster e integração real do Argo CD permanecem pendentes. Os manifests desta entrega preparam a implantação e ainda precisam da configuração e validação do ambiente.

A [base Terraform de HML](terraform/README.md) contém rede, EKS, serviços de dados e backend. Os valores iniciais e as limitações operacionais estão documentados. A [capacidade do worker](docs/worker-capacity.md) será ajustada por medições antes de habilitar autoscaling.
