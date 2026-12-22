# framoryx-platform

Plataforma de infraestrutura e implantação do Framoryx.

O chart Helm compartilhado em `charts/workload` gera os recursos Kubernetes a partir do `deploy/config.yaml` mantido por cada aplicação. Os exemplos são genéricos; a descoberta dos repositórios ocorre por convenção GitHub, sem catálogo fixo de serviços.

- [Organização e decisões](docs/arquitetura.md)
- [Uso do chart e contrato de configuração](docs/helm.md)
- [Descoberta, permissões e bootstrap GitOps](gitops/README.md)

EKS, um cluster inicial mínimo e Amazon MQ com RabbitMQ foram escolhidos para a infraestrutura. A base Terraform HML já está implementada e validada com providers simulados. Provisionamento AWS, publicação OCI do chart, publicação de imagens no ECR, instalação do cluster e integração real do Argo CD permanecem pendentes. Os manifests desta entrega preparam a implantação e ainda precisam da configuração e validação do ambiente.

A [base Terraform de HML](terraform/README.md) contém rede, EKS, serviços de dados e backend. Os valores iniciais e as limitações operacionais estão documentados. A [capacidade do worker](docs/worker-capacity.md) será ajustada por medições antes de habilitar autoscaling.


## Verificações e limites da entrega

A CI em [ci.yml](.github/workflows/ci.yml) separa lint Helm, testes de manifests/valores inválidos, renderização e empacotamento, formatação Terraform, validação/planos simulados de bootstrap e HML, Trivy, Gitleaks e validação de workflows. O agregador exige sucesso dos jobs obrigatórios. O [workflow reutilizável](.github/workflows/validate-config.yml) permite que cada aplicação valide seus values contra uma revisão fixa do chart.

Essa evidência cobre o código de infraestrutura e a geração dos manifests. Não executa plano real, apply, deploy, teste no API server, descoberta real do Argo CD ou conectividade AWS. O [desenho da arquitetura](docs/arquitetura.md) diferencia essas fronteiras e lista os critérios antes do primeiro deploy.
