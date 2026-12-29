# Organização da plataforma

## Responsabilidades e decisões

A plataforma fornece o chart compartilhado, as políticas GitOps, o bootstrap Kubernetes e a observabilidade. Cada aplicação mantém seu `deploy/config.yaml` e escolhe a versão do template. Os values sobrescrevem ConfigMap, exposição, recursos, probes e HPA dentro do contrato do chart. Não há catálogo fixo de BFFs/serviços na plataforma.

As decisões confirmadas são Amazon EKS, um cluster inicial mínimo com possibilidade de múltiplos destinos, Amazon MQ com RabbitMQ e configuração junto da aplicação. A preparação multicluster não implementa mesh, comunicação entre clusters, balanceamento global ou failover.

A infraestrutura AWS foi separada em repositórios próprios, conforme a [ADR 0002](adrs/0002-separacao-repositorios-infra.md):

| Repositório | Responsabilidade |
| --- | --- |
| `framoryx-platform` | Charts, contratos Kubernetes/GitOps, bootstrap, observabilidade, bundle e tags do chart |
| [framoryx-infra-foundation](https://github.com/Framoryx/framoryx-infra-foundation) | Base AWS, rede, clusters privados, governança, namespaces aprovados e orquestração do bootstrap |
| [framoryx-infra-services](https://github.com/Framoryx/framoryx-infra-services) | Serviços AWS sob demanda e identidades dos workloads |
| [framoryx-infra-modules](https://github.com/Framoryx/framoryx-infra-modules) | Módulos Terraform reutilizáveis |

A infraestrutura ainda não foi aplicada. Código validado não equivale a ambiente provisionado.

## Estado e limites

| Capacidade | Responsável | Evidência ainda necessária no ambiente |
| --- | --- | --- |
| Chart de workload `0.2.0` | Platform | API server, dependências e comportamento de cada aplicação |
| Contrato de inventário e bundle | Platform | Inventário real gerado pela foundation |
| Bootstrap privado | Platform executado pela foundation | Conectividade, instalação e prontidão reais |
| GitOps | Platform | Leitura Git e Applications reais, sincronização manual |
| Grafana Cloud | Platform | Consulta real de métrica, log e trace na stack |
| Base AWS, clusters e namespaces aprovados | Foundation | Plano real, quotas, capacidade, IAM e custo |
| Serviços AWS e identidades | Services | Solicitações revisadas das aplicações |
| Entrega de imagem | Aplicações e Services | Publicação das aplicações e PR de digest ainda pendentes |
| Autoscaling | Platform e aplicações | Métricas/capacidade da aplicação; sem KEDA/VPA/autoscaler de nós |

A prova local coordenada das aplicações no kind continua sendo uma evidência própria. Ela não comprova Amazon MQ/S3, IAM, certificados, capacidade ou recuperação em HML.

## Fluxo de entrega e configuração

O Platform publica as tags `workload-<versão>` por workflow manual na própria `main`. A foundation fixa um SHA do Platform, gera o inventário e o bundle com `scripts/package-bundle.py` e executa o bootstrap no CodeBuild privado. O [contrato de entrega](delivery.md) detalha o inventário, o bundle e as responsabilidades de cada etapa.

Cada aplicação valida seus values contra uma revisão fixa, informa a versão do template e adere com o topic `framoryx-deploy`. O ApplicationSet fixa o SHA da configuração/values e filtra workload habilitado, cluster local e namespace/versão autorizados. O chart vem de `workload-<versão>` em `platform.repository`. As versões permitidas são `0.1.0` e `0.2.0`.

AppProject e ApplicationSet são gerados somente pelo bootstrap; não há manifestos estáticos concorrentes em `gitops/hml`. Os namespaces vêm da lista aprovada pela foundation, por padrão `framoryx-hml`, e não das identidades IAM. A branch padrão da aplicação é a origem efetiva neste recorte. Sincronização, prune e promoção de produto continuam manuais.

A exposição do chart usa HTTPRoute quando habilitada, mas Gateway API/controlador, Gateway, DNS e entrada pública estão adiados. Sem essas dependências, a rota não deve ser habilitada. O Argo fica ClusterIP, sem admin padrão ou acesso anônimo. A administração exige acesso Kubernetes/RBAC por uma conexão autorizada à VPC.

### Contexto e componentes

```mermaid
flowchart LR
    Owner["Responsáveis pelas aplicações"] --> AppRepo["Repositório da aplicação\ndeploy/config.yaml e código"]
    Admin["Operação da plataforma"] --> PlatformRepo["framoryx-platform\ncharts, bootstrap e observabilidade"]
    Infra["Governança da infraestrutura"] --> FoundationRepo["framoryx-infra-foundation\nbase AWS e clusters"]
    Infra --> ServicesRepo["framoryx-infra-services\nserviços e identidades"]
    ModulesRepo["framoryx-infra-modules\nmódulos versionados"] --> FoundationRepo
    ModulesRepo --> ServicesRepo
    AppRepo -->|"solicitação revisada"| ServicesRepo
    FoundationRepo -->|"saídas não sensíveis em S3"| ServicesRepo
    PlatformRepo -->|"SHA fixado e package-bundle"| FoundationRepo
    FoundationRepo --> Build["CodeBuild temporário\nacesso privado ao EKS"]
    Build --> Argo["Argo CD por cluster"]
    AppRepo --> Argo
    PlatformRepo -->|"tags workload-*"| Argo
    Argo --> K8s["Workloads autorizados\nsincronização manual"]
    Build --> Monitoring["Collector, dashboard e canário\nGrafana Cloud existente"]
```

As relações representam o código e os contratos previstos; não indicam recursos ativos.

## Ownership e segurança

| Responsável | Recursos e decisões |
| --- | --- |
| Foundation | Estado e artefatos de entrega, rede, EKS, CodeBuild, namespaces aprovados, roles de provisionamento e SHA fixado do Platform |
| Services | Serviços AWS sob demanda e Pod Identity em namespaces aprovados, com estado separado |
| Modules | Módulos Terraform sem estado, consumidos por revisão imutável |
| Bootstrap do Platform | metrics-server, Argo, observabilidade, namespaces aprovados e políticas administrativas |
| Argo CD | Recursos de workloads permitidos pelo projeto, com sincronização manual |
| Aplicação | Imagem/digest, configuração sem segredos, probes, orçamento, processamento e recuperação |
| Organização/operação | Entradas e segredos, acesso administrativo, quotas, custos e regras de proteção do Git |

Um mesmo objeto não deve ser reconciliado simultaneamente por Terraform, scripts e Argo. O Platform não contém recursos AWS, IAM ou estados; os arquivos legados ainda presentes serão removidos em etapa coordenada com a foundation.

O inventário é validado com campos fixos, repositórios de origem exatos e namespaces sem nomes reservados. O bundle inclui somente arquivos conhecidos, é reprodutível e só é gerado quando o checkout corresponde ao SHA informado. A transferência ao CodeBuild exige VersionId e SHA-256.

Pod Identity vincula permissões S3/Secret a cluster, namespace e ServiceAccount. Isso não implementa adapters AWS nem elimina a necessidade de SDK/configuração compatíveis nas aplicações. Um namespace aprovado no AppProject também não concede, por si só, permissões AWS. O mTLS do serviço de mídia depende da identidade do certificado validada pela aplicação; terminar TLS em um futuro mesh/proxy exige revisar esse contrato e as probes.

O CodeBuild precisa de saída HTTPS para AWS, GitHub, Helm e Grafana Cloud. Essa regra e sua exceção de scan pertencem à foundation.

## Observabilidade e prontidão

O collector envia OTLP ao Grafana Cloud e coleta métricas/eventos/logs Kubernetes. O bootstrap aguarda o Operator e o collector, envia uma métrica sintética, um log JSON e um span correlacionados e consulta os três produtos da stack. Sem esses sinais, o bootstrap falha. A [documentação de observabilidade](../observability/README.md) distingue token de ingestão, token de API e o dashboard próprio do app Kubernetes Monitoring Cloud.

A prova não substitui as métricas de negócio nem a instrumentação das aplicações. Antes de habilitar os workloads, são necessárias imagens ECR/digests, profiles remotos/S3, usuários de banco/broker, segredos e certificados, probes, capacidade e testes funcionais no ambiente.

## Próximos marcos

1. Concluir a foundation, o services e os modules e remover os arquivos legados deste repositório.
2. Publicar as tags do chart na `main` e fixar o SHA aprovado do Platform na foundation.
3. Executar provisionamento e bootstrap e comprovar os três sinais no Grafana Cloud.
4. Preparar imagens, configurações remotas e serviços/identidades de cada aplicação via Services.
5. Habilitar um workload por vez, revisar o diff e sincronizar manualmente.
6. Testar a jornada coordenada, falhas/retomada, rollback e uso de recursos antes de autoscaling.
