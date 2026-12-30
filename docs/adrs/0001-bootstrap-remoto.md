# ADR 0001 — Foundation persistente e bootstrap privado de HML

Status: substituída pela [ADR 0002](0002-separacao-repositorios-infra.md) quanto à localização e à separação dos states; primeira execução na AWS pendente.

## Contexto

A conta ainda não possui uma role OIDC preparada para GitHub Actions. O endpoint EKS deve continuar privado. Um runner efêmero não pode guardar como única cópia o estado local da infraestrutura que cria seu próprio backend. Também precisamos distinguir recursos AWS, componentes administrativos Kubernetes e workloads das aplicações, evitando que dois reconciliadores disputem o mesmo recurso.

## Decisão

A foundation inicial é uma stack CloudFormation, executada manualmente na `main` com credencial inicial da organização. Ela mantém buckets S3 e chaves KMS separados para estado e artefatos de entrega, o provider OIDC criado ou reutilizado e as roles de plano/aplicação. Seu estado é mantido pelo CloudFormation; não depende de um arquivo Terraform local no runner. O antigo `terraform/bootstrap`, nunca aplicado neste projeto, foi substituído. Não existem dois caminhos oficiais para criar os mesmos recursos.

Terraform usa o backend S3 com lockfile nativo e controla os recursos HML: rede, EKS/addons/grupos de nós, PostgreSQL, Amazon MQ, buckets de arquivos, ECR, identidades de workload e projeto CodeBuild. O bootstrap entrega os valores dos tokens via Secrets Manager fora do Terraform. A senha RabbitMQ permanece sensível no estado por limitação do contrato do provider.

O bootstrap Kubernetes ocorre por CodeBuild temporário dentro da VPC. Um bundle S3 com VersionId e SHA-256 contém scripts, configuração e inventário da revisão aplicada. Um build por cluster instala componentes administrativos e verifica a ingestão de métrica, log e trace no Grafana Cloud. Não se abre o endpoint EKS nem se mantém runner ou servidor administrativo permanente.

Scripts/Helm controlam metrics-server, Argo CD, observabilidade, namespaces e permissões administrativas. Argo CD controla somente workloads autorizados pelo AppProject, descobertos por convenção em seus repositórios. A sincronização dos workloads continua manual. Terraform não passa a controlar os mesmos objetos Kubernetes.

## Consequências

- A primeira credencial continua necessária para criar/atualizar a foundation; o provisionamento normal passa a usar sessões OIDC temporárias.
- Foundation e HML têm ciclos de vida separados; remover um workload não remove o backend.
- Plans e estado contêm dados sensíveis e ficam em S3 privado com KMS. Não são publicados como artifacts do GitHub.
- O bootstrap exige saída de rede, capacidade dos nós e permissões compatíveis. A validação estática não comprova essas condições.
- A role de aplicação é privilegiada dentro do escopo de infraestrutura; as políticas não substituem controle da `main`, revisão de código ou políticas da conta.
- Multicluster significa vários destinos na mesma instalação/região, com dados compartilhados. Não implica mesh ou failover.
- O dashboard e a prova canário pertencem à plataforma; a prontidão funcional de cada aplicação exige validação própria.

## Alternativas não adotadas

Manter o bootstrap Terraform em estado local de um runner efêmero deixaria uma dependência de guarda/migração adicional no primeiro uso. Runner permanente/bastion acrescentaria operação e superfície de acesso. Abrir o EKS público para um runner hospedado mudaria a fronteira de rede. Nesta entrega, CloudFormation persistente e CodeBuild temporário resolvem essas necessidades sem esses componentes.

## Operação

O procedimento, entradas e limites estão em [entrega de HML](../delivery.md). Esta decisão não autoriza a execução do provisionamento nem afirma que o ambiente foi criado.
