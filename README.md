# framoryx-platform

Plataforma de infraestrutura e implantação do Framoryx.

O chart Helm compartilhado em `charts/workload` gera recursos Kubernetes a partir do `deploy/config.yaml` mantido por cada aplicação. A descoberta usa convenções GitHub, sem catálogo fixo de serviços na plataforma.

A entrega de HML está implementada como código: foundation CloudFormation persistente, Terraform AWS, bootstrap temporário dentro da VPC, Argo CD por cluster e observabilidade no Grafana Cloud. A primeira execução depende do cadastro das variáveis e dos segredos da organização, da promoção desta revisão para `main` e do disparo manual dos workflows. Nenhum recurso AWS foi provisionado ou sinal recebido no Grafana Cloud durante o desenvolvimento desta entrega.

- [Preparação da organização e operação de HML](docs/delivery.md)
- [Arquitetura, responsabilidades e limites](docs/arquitetura.md)
- [Terraform e capacidade inicial](terraform/README.md)
- [Chart e contrato de configuração](docs/helm.md)
- [Descoberta e permissões GitOps](gitops/README.md)
- [Coleta, dashboard e prova de ingestão no Grafana Cloud](observability/README.md)
- [Capacidade e evolução da escala do worker](docs/worker-capacity.md)

## Primeira execução

1. Cadastrar as entradas descritas em [entrega de HML](docs/delivery.md), concedendo acesso somente a este repositório.
2. Na `main`, executar **Bootstrap inicial da plataforma HML**, com a confirmação `APLICAR HML`.
3. Executar **Provisionamento e bootstrap de HML**, operação `plan`, e revisar as mudanças.
4. Executar o mesmo workflow com operação `apply` e confirmação `APLICAR HML`. Essa execução produz um novo plano, aplica exatamente esse arquivo e inicializa os componentes do cluster.
5. Conferir o resultado da prova de métrica, log e trace na stack Grafana. O bootstrap falha se não reconhecer os três sinais.

O provisionamento gera custos. HML inicia com um cluster e permite ampliar a quantidade explicitamente. Banco, broker e arquivos são compartilhados entre os clusters dessa mesma instalação; isso não implementa failover multicluster.

## Validação e fronteiras

A [CI](.github/workflows/ci.yml) separa lint/renderização Helm, testes, formatação Terraform, validação e planos simulados, validação CloudFormation, segurança Terraform/CloudFormation, segredos e workflows. O agregador exige sucesso dos jobs obrigatórios. O [workflow reutilizável](.github/workflows/validate-config.yml) permite que cada aplicação valide seus values contra uma revisão fixa do chart.

Os testes locais e a CI de validação não acessam a conta AWS nem comprovam ingestão real. Essa evidência será produzida pelo workflow manual. A publicação das imagens das aplicações, adaptação dos seus profiles AWS, credenciais de banco/broker, certificados e habilitação dos workloads continuam com etapas próprias. A plataforma pode estar instalada com todas as aplicações ainda desabilitadas.
