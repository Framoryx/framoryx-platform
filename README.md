# framoryx-platform

Plataforma Kubernetes e de implantação do Framoryx.

O chart Helm compartilhado em `charts/workload` gera recursos Kubernetes a partir do `deploy/config.yaml` mantido por cada aplicação. A descoberta usa convenções GitHub, sem catálogo fixo de serviços. Este repositório também mantém o bootstrap Kubernetes executado dentro da VPC: metrics-server, Argo CD por cluster, observabilidade no Grafana Cloud e a prova canário de métrica, log e trace.

Recursos AWS, IAM e estados Terraform não pertencem a este repositório. A infraestrutura é organizada em quatro repositórios:

| Repositório | Responsabilidade |
| --- | --- |
| `framoryx-platform` | Charts, contratos Kubernetes/GitOps, bootstrap Kubernetes, observabilidade e versões publicadas do chart |
| [framoryx-infra-foundation](https://github.com/Framoryx/framoryx-infra-foundation) | Base AWS, rede, clusters privados, governança, namespaces aprovados e orquestração do bootstrap |
| [framoryx-infra-services](https://github.com/Framoryx/framoryx-infra-services) | Serviços AWS sob demanda e identidades dos workloads, restritas aos namespaces aprovados |
| [framoryx-infra-modules](https://github.com/Framoryx/framoryx-infra-modules) | Módulos Terraform reutilizáveis, consumidos por revisão imutável |

Os repositórios de infraestrutura são privados. Os links acima exigem acesso à organização.

- [Arquitetura, responsabilidades e limites](docs/arquitetura.md)
- [Contrato de entrega com a foundation](docs/delivery.md)
- [Separação dos repositórios de infraestrutura](docs/adrs/0002-separacao-repositorios-infra.md)
- [Chart e contrato de configuração](docs/helm.md)
- [Descoberta e permissões GitOps](gitops/README.md)
- [Coleta, dashboard e prova de ingestão no Grafana Cloud](observability/README.md)
- [Capacidade e evolução da escala do worker](docs/worker-capacity.md)

## Entradas e saídas

- Entrada: o inventário não sensível definido em [kubernetes/inventory.schema.json](kubernetes/inventory.schema.json), produzido pela foundation após o provisionamento.
- Saída: um bundle reprodutível gerado por `scripts/package-bundle.py`, com os arquivos do bootstrap e o inventário validado. A foundation transfere esse bundle ao CodeBuild privado com VersionId e SHA-256.
- Versões do chart: tags `workload-<versão>` publicadas pelo workflow manual [Publicar versões do chart de workload](.github/workflows/release-workload.yml), a partir de [kubernetes/workload-releases.json](kubernetes/workload-releases.json).

## Validação

A [CI](.github/workflows/ci.yml) executa lint e renderização Helm, testes do chart, do bootstrap, do bundle, da observabilidade e dos workflows, scan Trivy dos manifests renderizados com bloqueio de achados altos e críticos, Gitleaks e actionlint. O agregador exige sucesso de todos os jobs. O [workflow reutilizável](.github/workflows/validate-config.yml) permite que cada aplicação valide seus values contra uma revisão fixa do chart.

Os testes não acessam AWS, clusters ou Grafana Cloud. A infraestrutura ainda não foi aplicada; a evidência real depende da primeira execução orquestrada pela foundation.
