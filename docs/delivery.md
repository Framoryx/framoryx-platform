# Entrega e operação de HML

## Escopo e pré-requisitos

Esta é a entrada oficial para criar HML a partir da `main`. Os workflows são manuais, compartilham uma fila de execução e não cancelam um provisionamento anterior automaticamente. A confirmação `APLICAR HML` é obrigatória nas operações que modificam infraestrutura. Isso é uma confirmação operacional; não representa uma aprovação protegida por GitHub Environment.

O cadastro da organização é o pré-requisito externo desta entrega. A conta precisa ter acesso aos serviços, quotas e orçamento suficientes. O preflight consulta identidade, zonas e compatibilidade de versões/classes; ele não reserva capacidade nem garante aprovação de quotas, existência de capacidade física ou ausência de restrições por SCP. Nenhum teste com mocks substitui a primeira execução na conta.

Autorize os segredos somente para `framoryx-platform`. Não coloque credenciais nos arquivos de configuração das aplicações, nos values Helm, em argumentos de comandos ou nos logs.

## Variáveis da organização

| Nome | Obrigatória | Conteúdo |
| --- | --- | --- |
| `AWS_ACCOUNT_ID` | Sim | Conta AWS de destino, com 12 dígitos |
| `AWS_REGION` | Sim | Região AWS usada por todos os recursos desta instalação |
| `GRAFANA_CLOUD_OTLP_URL` | Sim | Endpoint do cartão OpenTelemetry, no formato `https://otlp-gateway-REGIAO.grafana.net/otlp` |
| `GRAFANA_CLOUD_OTLP_INSTANCE_ID` | Sim | Instance ID numérico do mesmo cartão OpenTelemetry |
| `GRAFANA_CLOUD_STACK_URL` | Sim | Origem da stack, como `https://nome.grafana.net`, sem caminho ou credenciais |
| `FRAMORYX_HML_CONFIG_JSON` | Não | Objeto JSON com sobrescritas da configuração HML; vazio equivale a `{}` |
| `GRAFANA_CLOUD_METRICS_DATASOURCE_UID` | Não | UID Prometheus; necessário se a descoberta automática for ambígua |
| `GRAFANA_CLOUD_LOGS_DATASOURCE_UID` | Não | UID Loki; necessário se a descoberta automática for ambígua |
| `GRAFANA_CLOUD_TRACES_DATASOURCE_UID` | Não | UID Tempo; necessário se a descoberta automática for ambígua |

Os nomes globais de buckets são derivados do prefixo, conta e região. Os nomes IAM e a stack foundation também usam o prefixo. Depois de criar HML, trocar prefixo, região ou conta equivale a escolher outra instalação e exige revisão de migração e custos.

## Segredos da organização

| Nome | Uso |
| --- | --- |
| `AWS_BOOTSTRAP_ACCESS_KEY_ID` | Identificador da credencial inicial que cria/atualiza a foundation |
| `AWS_BOOTSTRAP_SECRET_ACCESS_KEY` | Chave secreta dessa credencial inicial |
| `AWS_BOOTSTRAP_SESSION_TOKEN` | Opcional; obrigatório quando a credencial inicial for temporária |
| `MQ_PASSWORD` | Senha do usuário RabbitMQ informado na configuração |
| `GRAFANA_CLOUD_TOKEN` | Access policy token de ingestão, com `metrics:write`, `logs:write` e `traces:write` |
| `GRAFANA_CLOUD_API_TOKEN` | Service account token da stack com publicação de dashboard e consulta às fontes, por exemplo papel Editor |
| `GITHUB_DISCOVERY_TOKEN` | Token persistente de leitura para descoberta dos repositórios e leitura de Git privado pelo Argo CD |

O token GitHub precisa ler os repositórios que aderirem à convenção, incluindo este repositório de plataforma, e os metadados necessários para enumerá-los. Conceda somente leitura de conteúdo/metadados nos repositórios selecionados e autorize o acesso à organização quando suas políticas exigirem. Um `GITHUB_TOKEN` efêmero de uma execução não serve como credencial persistente do Argo CD.

A credencial inicial precisa administrar a stack CloudFormation, os dois buckets/KMS e as roles/políticas IAM declaradas em [foundation/hml.json](../foundation/hml.json), incluindo criar ou reutilizar o provider OIDC do GitHub. CloudFormation usa a identidade do chamador nesta entrega. A configuração não exige registrar uma chave administrativa genérica como credencial das aplicações. Após o bootstrap, o provisionamento usa as roles OIDC com credenciais temporárias; remova ou desabilite a chave inicial quando não houver necessidade de atualizar a foundation, reativando um acesso controlado quando necessário.

Os tokens Grafana/GitHub são gravados no Secrets Manager fora do Terraform e entregues ao build por referências de segredo. O token de ingestão chega ao collector por Secret Kubernetes; não integra os values. O token de API é usado pelo processo temporário para dashboard/verificação. A senha RabbitMQ é sensível, mas o provider a mantém no estado e no plano Terraform; ambos ficam em S3 privado com KMS. O segredo administrativo PostgreSQL é gerenciado pelo RDS e não é uma credencial compartilhada das aplicações.

## Configuração de capacidade e identidades

`cluster_count` é uma entrada de cada workflow, com padrão `1`. Na ausência de um mapa `clusters` explícito, são gerados aliases `hml-1`, `hml-2` e assim por diante. Se o JSON informar o mapa, sua quantidade deve corresponder à entrada. Alterar essa quantidade pode criar ou remover clusters; exclusões e substituições são bloqueadas por padrão.

O prefixo padrão é `framoryx-hml`; o nome AWS do EKS concatena prefixo e alias, por exemplo `framoryx-hml-hml-1`. A configuração das aplicações usa o alias `hml-1`, enquanto a telemetria usa o nome AWS completo.

As sobrescritas aceitas são `name_prefix`, `vpc_cidr`, `availability_zones`, `nat_mode`, `kubernetes_version`, `admin_principal_arns`, `clusters`, `rds_engine_version`, `rds_instance_class`, `rds_multi_az`, `mq_engine_version`, `mq_instance_type`, `mq_deployment_mode`, `mq_username`, `ecr_repositories` e `workload_identities`. Os tipos e limites do Terraform continuam obrigatórios. Segredos não pertencem a esse JSON.

Se versões e zonas forem omitidas, o preflight seleciona as zonas necessárias, a versão EKS padrão em suporte padrão na região, os addons compatíveis, a versão PostgreSQL padrão disponível para a classe e uma versão RabbitMQ suportada pelo tipo e modo escolhidos. Para reprodutibilidade operacional, registre as versões aprovadas no JSON depois de revisar o primeiro plano. Aumentar o número de clusters não instala mesh, failover ou balanceamento entre eles.

Exemplo de configuração sem segredos, a adaptar antes de habilitar uma aplicação:

```json
{
  "ecr_repositories": ["framoryx-hml-example"],
  "workload_identities": {
    "example": {
      "cluster": "hml-1",
      "namespace": "framoryx-hml",
      "service_account": "example",
      "s3_permissions": {
        "originals": {"read": true},
        "archives": {"write": true, "prefixes": ["jobs/"]}
      }
    }
  }
}
```

Os buckets de originais/ZIPs usam KMS; as identidades recebem somente as operações de chave necessárias ao acesso S3 autorizado. Chaves KMS e requisições acrescentam custo.

Os nomes ECR devem começar com o prefixo da instalação seguido de hífen. As chaves semânticas `originals` e `archives` são resolvidas para os buckets efetivos. Cada identidade exige ao menos uma permissão explícita de S3 ou ARN exato de Secret da mesma conta/região. Pod Identity associa cluster, namespace e ServiceAccount; não cria nem disponibiliza credenciais administrativas para a aplicação. Namespaces adicionais declarados nas identidades são criados pelo bootstrap e entram na lista permitida do AppProject local. Isso não é isolamento completo por equipe; workloads de um namespace compartilham seu domínio de confiança.

## Primeira execução e atualizações

1. Promover a revisão aprovada para `main`, cadastrar as entradas e revisar orçamento, quotas e controles da conta.
2. Executar **Bootstrap inicial da plataforma HML** com `confirmation=APLICAR HML` e a quantidade desejada. O workflow cria/atualiza a stack persistente, depois publica as tags dos charts declarados em [workload-releases.json](../foundation/workload-releases.json). Tags existentes não são sobrescritas; proteja `workload-*` contra alteração e remoção nas regras do repositório.
3. Executar **Provisionamento e bootstrap de HML** com `operation=plan`. O plano é armazenado em S3 privado; o resumo informa o commit e as contagens de criação, atualização e exclusão. Para revisão detalhada, um operador autorizado deve consultar o plano protegido sem publicá-lo como artefato do GitHub.
4. Depois de revisar entradas e alterações, executar `operation=apply`, mesma quantidade/configuração e `confirmation=APLICAR HML`. Essa execução gera seu próprio plano e aplica exatamente esse arquivo, validado por VersionId e SHA-256. O plano de uma execução anterior não é automaticamente promovido. Não há pausa de aprovação externa entre os jobs de plano e aplicação.
5. A etapa seguinte grava as versões dos três segredos de integração no Secrets Manager. Por fim, um job por cluster envia um bundle verificado ao CodeBuild dentro da VPC e aguarda seu resultado. Os jobs de cluster são sequenciais, cada qual com build temporário e prazo limitado.
6. Confirmar a conclusão do bootstrap e a verificação dos três sinais na stack. O dashboard de UID `framoryx-hml` é publicado de forma idempotente. Um HTTP 200 sem a evidência esperada não aprova a verificação.

O workflow usa somente `main` no trust OIDC, com audiência STS e subjects exatos do repositório, incluindo os identificadores imutáveis quando aplicáveis. A role de plano consulta metadados e gerencia apenas os arquivos de plano/lock necessários; a role de aplicação provisiona os serviços e identidades previstos. Ela continua sendo uma identidade privilegiada de infraestrutura: revisão da `main` e das permissões da organização é essencial.

`allow_deletions` permanece desabilitado por padrão. Habilite-o somente após revisão das exclusões/substituições. Esta entrega não fornece workflow automático de `destroy`; exclusão de ambiente, backups e migrações exigem procedimento específico. A foundation protege seu estado e não deve ser removida junto dos workloads.

## Bootstrap privado e prova de observabilidade

O API server EKS permanece privado no caminho automatizado. O runner GitHub não precisa acessá-lo diretamente: o CodeBuild temporário usa subnets privadas e a saída NAT para baixar artefatos e falar com AWS/GitHub/Grafana. Seu security group não recebe entrada. Não é mantido um runner permanente, bastion ou túnel público.

O build recebe um bundle S3 versionado e verificado por hash, valida o inventário e instala ferramentas/charts fixados por checksum. Instala metrics-server, Argo CD, CRDs/controlador de observabilidade e o collector. Argo é ClusterIP, sem admin padrão, Dex ou acesso anônimo; a operação administrativa usa Kubernetes/RBAC por uma conexão autorizada à VPC, por exemplo o modo `argocd --core` em uma estação com acesso.

A instalação aguarda os componentes ficarem prontos. Em seguida envia métrica, log JSON e trace OTLP pelo collector interno e consulta Prometheus, Loki e Tempo da stack. A prova exige a métrica positiva e os identificadores esperados no log e no trace. Consulte o [contrato de observabilidade](../observability/README.md) para campos, permissões e limites. A publicação do dashboard próprio não ativa automaticamente o app Kubernetes Monitoring Cloud ou suas recording rules.

O processo encerra seus forwards e arquivos temporários. Em cancelamento ou timeout, o orquestrador solicita a interrupção somente do CodeBuild iniciado por aquela execução. Os recursos AWS provisionados, Argo, collector e workloads desejados permanecem no ambiente: eles são a instalação, não processos locais de desenvolvimento abandonados.

## Pendências das aplicações

Instalar a plataforma não habilita automaticamente o produto. Antes de sincronizar workloads, ainda é necessário publicar imagens no ECR e fixar digests reais, configurar profiles remotos/S3 do worker, usuários e permissões de banco/broker, segredos, certificados mTLS, probes e capacidade. O grupo de extração começa com desejado zero e não há autoscaler de nós. O nó de sistema inicial é destinado a Argo, observabilidade e addons, com as aplicações desabilitadas; medir consumo e margem antes de habilitá-las. O dimensionamento pode ser sobrescrito por `clusters.<alias>.node_pools` no JSON da organização.

Gateway/controlador, DNS, exposição pública, API Gateway, WAF, KEDA/VPA, alertas e bibliotecas compartilhadas continuam fora desta entrega. O [roadmap da arquitetura](arquitetura.md) separa a prontidão da plataforma da jornada de aplicação em HML.

## Referências

- [OIDC GitHub Actions na AWS](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws)
- [CodeBuild com VPC](https://docs.aws.amazon.com/codebuild/latest/userguide/vpc-support.html)
- [Decisão de ownership do bootstrap](adrs/0001-bootstrap-remoto.md)
