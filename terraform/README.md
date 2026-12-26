# Terraform de homologação

## Estrutura e ownership

- `environments/hml` compõe rede, clusters EKS, serviços de dados, identidades e bootstrap privado.
- `modules` contém as implementações compartilhadas e testes simulados.
- A foundation S3/KMS/OIDC é mantida por CloudFormation em [foundation/hml.json](../foundation/hml.json), fora deste root Terraform.

O caminho oficial de execução é o [workflow manual de HML](../docs/delivery.md). Ele prepara as variáveis a partir da organização, consulta compatibilidade regional, configura o backend e protege plano/inventário no S3. Não exige criar arquivos `terraform.tfvars` e `backend.hcl` no runner. Os exemplos locais continuam ilustrativos para operadores; não são outro bootstrap.

Esta entrega foi validada com providers simulados. Nenhum recurso AWS foi criado e nenhum plano real foi executado durante seu desenvolvimento.

## Entradas e proteção de segredos

O workflow exige conta/região e deriva os buckets globais do prefixo, conta e região. Escolhe versões/zonas compatíveis quando omitidas; sobrescritas aprovadas ficam em `FRAMORYX_HML_CONFIG_JSON`. Um mapa `clusters` explícito deve ter a mesma quantidade informada em `cluster_count`.

A senha RabbitMQ chega por `TF_VAR_mq_password`, a partir do segredo `MQ_PASSWORD`. O provider mantém a senha no estado/plano, embora a saída seja sensível. O RDS gerencia sua senha administrativa no Secrets Manager. Usuários específicos de banco/broker e a entrega das credenciais das aplicações permanecem responsabilidade da etapa de aplicação; não distribuir o segredo administrativo do banco.

Os tokens Grafana/GitHub não são variáveis Terraform. Terraform cria apenas os metadados dos três segredos; o workflow grava seus valores no Secrets Manager depois do apply. O CodeBuild obtém essas referências para o bootstrap.

## Backend e planos

CloudFormation mantém buckets e chaves KMS separados para estado e artefatos de entrega, além de roles OIDC. Isso elimina estado local de bootstrap em runner efêmero. A [ADR de bootstrap](../docs/adrs/0001-bootstrap-remoto.md) define esse limite. O antigo root `terraform/bootstrap` foi substituído; não o execute nem importe os mesmos recursos em outro estado.

HML usa backend S3 com lockfile nativo. Os buckets têm criptografia KMS, bloqueio público e versionamento. Estado não recebe expiração; planos/bundles de entrega têm retenção curta. As aplicações não recebem acesso ao estado. As permissões do CodeBuild limitam a leitura ao prefixo de bundles de bootstrap, sem acesso aos planos sensíveis.

O workflow `plan` salva o arquivo binário e seu manifesto com VersionId e SHA-256. Em uma execução `apply`, o job de plano produz um novo arquivo e o job seguinte aplica exatamente essa versão, conferindo conta, região, foundation e commit. Não há aprovação externa entre esses jobs. Uma execução anterior de `plan` serve para revisão, não como arquivo automaticamente promovido. Exclusões/substituições são bloqueadas por padrão; `allow_deletions` exige opção explícita.

## Validação sem AWS

A partir da raiz do repositório:

```sh
terraform fmt -check -recursive terraform
terraform -chdir=terraform/environments/hml init -backend=false -input=false -lockfile=readonly
terraform -chdir=terraform/environments/hml validate
terraform -chdir=terraform/environments/hml test
terraform -chdir=terraform/modules/cluster-bootstrap init -backend=false -input=false -lockfile=readonly
terraform -chdir=terraform/modules/cluster-bootstrap validate
terraform -chdir=terraform/modules/cluster-bootstrap test
terraform -chdir=terraform/modules/workload-identity init -backend=false -input=false -lockfile=readonly
terraform -chdir=terraform/modules/workload-identity validate
terraform -chdir=terraform/modules/workload-identity test
```

Os testes usam `mock_provider` e `command=plan`, sem credenciais AWS. A CI instala ferramentas por checksum, usa lockfiles, valida a foundation com cfn-lint e executa scans de segurança. Testes simulados não verificam quotas, capacidade regional, IAM efetivo, conectividade privada ou custos.

## Capacidade e disponibilidade iniciais

| Item | Padrão HML | Consequência |
| --- | --- | --- |
| Clusters | Um alias `hml-1` | Mais entradas criam controles EKS e custos adicionais |
| Nós de sistema | Um nó `t3.medium` | Argo/observabilidade/addons precisam caber; ajustar após revisão e medição |
| Grupo de extração | `t3.large`, desejado/mínimo zero | Exige habilitação de capacidade antes dos workloads |
| NAT | Um gateway compartilhado | Falha da AZ afeta a saída das outras zonas |
| PostgreSQL | `db.t4g.micro`, Single-AZ | Sem standby de disponibilidade |
| RabbitMQ | `mq.t3.micro`, `SINGLE_INSTANCE` | Falha/manutenção interrompe o broker |
| Volumes dos nós | gp3 criptografado | Disco local segue o ciclo de vida dos nós |
| Logs EKS/PostgreSQL | 14 dias | Revisar necessidade operacional |

Disponibilidade dos tamanhos depende da região e da conta. NAT por AZ, RDS Multi-AZ e RabbitMQ com três zonas são opções explícitas com custo adicional. Todos os clusters deste root compartilham região, VPC, banco, broker e buckets; não há isolamento de ambiente ou failover entre clusters.

## Acesso, identidade e operação

O caminho automatizado mantém o EKS privado. GitHub usa as APIs AWS; CodeBuild executa temporariamente dentro da VPC para alcançar o API server. O build possui access entry EKS e permissões administrativas de bootstrap. Os demais acessos administrativos são ARNs estáveis da conta; o criador do cluster não recebe acesso implícito. O operador que usar kubectl fora do build precisa de conectividade autorizada à VPC.

Os grupos usam AL2023 x86_64. Terraform controla min/max/desired e instala versões compatíveis dos addons VPC CNI, CoreDNS, kube-proxy e Pod Identity Agent. Não há autoscaler de nós, KEDA ou VPA. A política CNI continua associada ao node role.

`workload_identities` gera role e associação Pod Identity vinculadas a cluster, namespace e ServiceAccount, com permissões explícitas de S3/Secrets Manager. A aplicação precisa usar a ServiceAccount correta e um SDK compatível com essa identidade. A associação IAM não implementa um adapter S3 nem torna uma aplicação automaticamente pronta para AWS.

Os serviços de dados aceitam os security groups dos nós configurados, em PostgreSQL 5432 e RabbitMQ AMQPS 5671. A console do broker não tem regra de entrada. TLS, certificados, usuários e permissões das aplicações precisam de configuração própria. Mudanças dos usuários RabbitMQ exigem procedimento específico, porque o provider não detecta integralmente essas alterações.

Não há expiração automática dos buckets de arquivos. A política de retenção de originais/ZIPs depende dos estados do produto. A limpeza ECR atinge imagens sem tag; preservar tags dos digests necessários a rollback. Uma remoção autorizada do RDS exige snapshot final com identificador único.

Cada EKS possui chave KMS; estado, artefatos de entrega e arquivos originais/ZIPs também usam chaves próprias. O acesso KMS das identidades de arquivos é limitado ao uso por S3 e ao contexto dos buckets autorizados. Os logs gerais do Amazon MQ são gerenciados pelo serviço e sua retenção ainda exige configuração operacional. Esses recursos, além de NAT/EKS/banco/broker/nós, acrescentam custo. Para ampliar a capacidade, sobrescreva `clusters.<alias>.node_pools` no JSON da organização, mantendo os pools e labels necessários ao destino do worker.

## Componentes instalados e etapas de aplicação

O bootstrap instala metrics-server, Argo CD, observabilidade e a prova canário no Grafana Cloud. Os manifests administrativos e Helm não ficam sob reconciliação simultânea do Terraform e do Argo. Consulte [GitOps](../gitops/README.md) e [observabilidade](../observability/README.md).

Publicação ECR das aplicações, profiles remotos, segredos/certificados de produto, DNS/Gateway/entrada pública e validação funcional ainda têm etapas próprias. O chart `0.2.0` permite direcionar o worker ao grupo de extração com `nodeSelector`/tolerations; `desired_size=0` deve ser revisto antes da adesão. Requests/limits de ephemeral-storage e scratch da aplicação são independentes do tamanho EBS dos nós.
