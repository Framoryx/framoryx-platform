# ADR 0002 — Separação da infraestrutura em repositórios próprios

Status: aceita; implementação em andamento. Nenhuma infraestrutura foi aplicada.

## Contexto

O `framoryx-platform` reunia charts Kubernetes, bootstrap, Terraform AWS, foundation CloudFormation e workflows de provisionamento. Ciclos de vida, permissões e revisores diferentes ficavam no mesmo repositório. O bootstrap também derivava os namespaces permitidos no Argo CD das identidades IAM dos workloads, acoplando a governança Kubernetes às roles de cada aplicação.

## Decisão

A responsabilidade é dividida em quatro repositórios:

| Repositório | Responsabilidade | Estado |
| --- | --- | --- |
| `framoryx-platform` | Charts, contratos Kubernetes/GitOps, bootstrap Kubernetes, observabilidade, bundle e tags do chart | Sem estado AWS |
| `framoryx-infra-foundation` | Base AWS, rede, clusters privados, governança, namespaces aprovados e orquestração do bootstrap | Estado próprio |
| `framoryx-infra-services` | Serviços AWS sob demanda e identidades dos workloads | Estado próprio, separado da foundation |
| `framoryx-infra-modules` | Módulos Terraform reutilizáveis | Sem estado |

- A foundation fixa um SHA completo do Platform em arquivo próprio, confirma que ele pertence à `main` e executa `scripts/package-bundle.py`. O CodeBuild recebe o bundle com VersionId e SHA-256 e executa `scripts/bootstrap-kubernetes.py`.
- O inventário segue [kubernetes/inventory.schema.json](../../kubernetes/inventory.schema.json) com `schemaVersion: 1`. Os repositórios de origem são fixos e o chart é lido de `platform.repository`.
- Os namespaces vêm da lista aprovada pela foundation, não de `workload_identities`. O Services só cria identidades nesses namespaces.
- O Services consome as saídas não sensíveis da foundation publicadas em S3, sem `terraform_remote_state`.
- As aplicações solicitam serviços por configuração revisada no Services e não recebem roles de provisionamento. Elas mantêm o mesmo `deploy/config.yaml` e a mesma adesão GitOps.
- O Platform publica as tags `workload-*` por workflow manual na própria `main`, sem acesso AWS.
- Os manifestos estáticos de `gitops/hml` foram removidos. AppProject e ApplicationSet são gerados somente pelo bootstrap.

## Consequências

- O Platform não contém recursos AWS, IAM ou estados. Os arquivos legados de Terraform, CloudFormation e provisionamento serão removidos em etapa coordenada, depois que a foundation assumir o fluxo.
- Uma mudança no bootstrap só chega aos clusters quando a foundation atualiza o SHA fixado. Isso torna a revisão explícita e permite reverter para um SHA anterior.
- Incluir um namespace exige mudança revisada na foundation. Uma identidade em namespace não aprovado é recusada pelo Services.
- Os repositórios de infraestrutura são privados. A leitura cruzada usa o token somente leitura `INFRA_REPOSITORY_TOKEN`, cadastrado pelo usuário. O Platform não depende dele.
- Gateway continua adiado até a definição do contrato de entrada pública.
- A primeira execução real ainda é necessária para comprovar rede, quotas, permissões e ingestão.

## Alternativas não adotadas

- Publicar o bundle em GitHub Releases acrescentaria um segundo canal versionado. O SHA fixado e o checksum no S3 já garantem imutabilidade.
- Manter um catálogo central de serviços no Platform recriaria o acoplamento entre a plataforma e as aplicações. A descoberta por convenção foi mantida.
- Continuar derivando namespaces das identidades IAM obrigaria o bootstrap a conhecer as roles das aplicações.

## Relação com a ADR 0001

A [ADR 0001](0001-bootstrap-remoto.md) continua válida para bootstrap privado por CodeBuild, bundle verificado e ownership entre scripts, Helm e Argo CD. A foundation persistente, o Terraform e os workflows de provisionamento descritos nela passam a pertencer aos repositórios de infraestrutura.
