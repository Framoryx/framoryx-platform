# Organização da plataforma

## Responsabilidades e decisões

A plataforma fornece o chart compartilhado, as políticas GitOps e o código da infraestrutura HML. Cada aplicação mantém seu `deploy/config.yaml` e escolhe a versão do template. Os values sobrescrevem ConfigMap, exposição, recursos, probes e HPA dentro do contrato do chart. Não há catálogo fixo de BFFs/serviços na plataforma.

As decisões confirmadas são Amazon EKS, um cluster inicial mínimo com possibilidade de múltiplos destinos, Amazon MQ com RabbitMQ e configuração junto da aplicação. A preparação multicluster não implementa mesh, comunicação entre clusters, balanceamento global ou failover. Todos os clusters desta instalação compartilham região, VPC, banco, broker e buckets.

A [entrega de HML](delivery.md) implementa o caminho de criação por workflows manuais na `main`: CloudFormation prepara a foundation persistente; Terraform provisiona AWS; um CodeBuild temporário dentro da VPC inicializa o Kubernetes privado, Argo CD e observabilidade. A primeira execução na conta/stack ainda está pendente. Código validado não equivale a ambiente provisionado.

## Estado e limites

| Capacidade | Implementação | Evidência ainda necessária no ambiente |
| --- | --- | --- |
| Chart de workload | `0.2.0`, schema, templates e exemplos | API server, dependências e comportamento de cada aplicação |
| Foundation | CloudFormation S3/KMS/OIDC e roles separadas | Primeira execução com credencial inicial da organização |
| Terraform HML | Rede, EKS/addons, RDS, MQ, S3, ECR e identidades | Plano real, quotas, capacidade, IAM e custo |
| Bootstrap privado | CodeBuild por cluster, bundle versionado e verificado | Conectividade, instalação e prontidão reais |
| GitOps | Argo local por cluster, descoberta opt-in e projeto restrito | Leitura Git e Applications reais, sincronização manual |
| Grafana Cloud | Collector, dashboard e canário de três sinais | Consulta real de métrica, log e trace na stack |
| Multicluster | Quantidade/mapa e bootstrap por alias | Cada destino novo precisa ser provisionado e validado |
| Entrega de imagem | ECR disponível por configuração | Publicação das aplicações e PR de digest ainda pendentes |
| Autoscaling | HPA opcional e metrics-server no bootstrap | Métricas/capacidade da aplicação; sem KEDA/VPA/autoscaler de nós |

A prova local coordenada das aplicações no kind permanece uma evidência própria. Ela não comprova Amazon MQ/S3, IAM, certificados, capacidade ou recuperação em HML. As aplicações podem permanecer desabilitadas enquanto a plataforma é validada.

## Fluxo de entrega e configuração

O repositório de plataforma instala componentes administrativos e publica as tags dos charts aprovados no bootstrap. Cada aplicação valida seus values contra uma revisão fixa, informa a versão do template e adere com topic `framoryx-deploy`. O ApplicationSet fixa o SHA da configuração/values, filtra workload habilitado, cluster local e namespace/versão autorizados. O chart vem de `workload-<versão>`. As versões atuais permitidas são `0.1.0` e `0.2.0`.

O ponto de entrada GitOps é o inventário aplicado. Os arquivos estáticos de `gitops/hml/` continuam como exemplos; não devem substituir os objetos gerados pelo bootstrap. A branch padrão da aplicação é a origem efetiva neste recorte. Sincronização, prune e promoção de produto continuam manuais. A publicação ECR e a atualização automática dos digests ainda têm implementação própria.

A exposição do chart usa HTTPRoute quando habilitada, mas Gateway API/controlador, Gateway, DNS e entrada pública não são instalados nesta entrega. Sem essas dependências, a rota não deve ser habilitada. O Argo fica ClusterIP, sem admin padrão ou acesso anônimo. Administração exige acesso Kubernetes/RBAC por uma conexão autorizada à VPC.

### Contexto e componentes

```mermaid
flowchart LR
    Owner["Responsáveis pelas aplicações"] --> AppRepo["Repositório da aplicação\ndeploy/config.yaml e código"]
    Admin["Operação da plataforma"] --> PlatformRepo["Repositório da plataforma\nHelm, foundation, Terraform e bootstrap"]
    AppRepo --> CI["CI de validação\ncontratos, testes e segurança"]
    PlatformRepo --> CI
    PlatformRepo --> Workflow["Workflows manuais na main\nexecução futura após cadastro da organização"]
    Workflow --> Foundation["CloudFormation\nbackend e OIDC persistentes"]
    Workflow --> IaC["Terraform HML\nplano protegido e apply"]
    IaC --> AWS["Recursos AWS\na provisionar"]
    Workflow --> Build["CodeBuild temporário\nacesso privado ao EKS"]
    Build --> Argo["Argo CD por cluster"]
    AppRepo --> Argo
    PlatformRepo --> Argo
    Argo --> K8s["Workloads autorizados\nsincronização manual"]
    Build --> Monitoring["Collector, dashboard e canário\nGrafana Cloud existente"]
```

As relações representam código de integração implementado; não indicam recursos já ativos. A plataforma conhece a organização e as permissões do ambiente, sem nomes fixos de aplicações.

### Topologia HML modelada

```mermaid
flowchart TB
    Runner["GitHub Actions\nOIDC após bootstrap inicial"] --> Foundation
    Runner --> Plan["Terraform\nAPIs AWS"]
    subgraph Account["Conta e região da organização"]
        Foundation["CloudFormation\nS3/KMS de estado e entrega\nroles OIDC"]
        ECR["ECR\nnomes recebidos por configuração"]
        Files["S3 de originais e ZIPs\nKMS e sem expiração automática"]
        subgraph Network["VPC e zonas configuradas"]
            NAT["NAT compartilhado por padrão\nsaída para serviços externos"]
            Build["CodeBuild temporário\nsem entrada pública"]
            subgraph EKS["EKS por alias de cluster"]
                Control["API server privado"]
                System["Nós de sistema\nArgo, observabilidade e addons"]
                Extraction["Nós de extração\ndesejado zero inicialmente"]
            end
            DB["RDS PostgreSQL privado\nSingle-AZ inicial"]
            MQ["Amazon MQ RabbitMQ privado\nSINGLE_INSTANCE inicial"]
        end
        Secrets["Secrets Manager\nRDS e integração do bootstrap"]
    end
    Build --> Control
    Build --> Secrets
    Build --> NAT
    EKS --> DB
    EKS --> MQ
    EKS -->|"Pod Identity com permissões explícitas"| Files
    EKS -->|"imagens a publicar e validar"| ECR
    System --> NAT
    NAT --> Cloud["Grafana Cloud existente\nmétricas, logs e traces"]
    DB --> Secrets
```

Configurar múltiplas zonas não torna os defaults RDS Single-AZ/MQ SINGLE_INSTANCE altamente disponíveis. O NAT compartilhado também concentra a saída em uma zona. A [capacidade inicial](../terraform/README.md) e suas sobrescritas são explícitas; mudar disponibilidade e quantidade altera o custo.

## Ownership e segurança

| Responsável | Recursos e decisões |
| --- | --- |
| CloudFormation foundation | Backend S3/KMS, artefatos de entrega, provider OIDC criado/reutilizado e roles de plano/aplicação |
| Terraform HML | Rede, EKS/addons/grupos, banco/broker, S3 de arquivos, ECR, Pod Identity e CodeBuild |
| Bootstrap scripts/Helm | metrics-server, Argo, observabilidade, namespaces e políticas administrativas |
| Argo CD | Recursos de workloads permitidos pelo projeto, com sincronização manual |
| Aplicação | Imagem/digest, configuração sem segredos, probes, orçamento, processamento e recuperação |
| Organização/operação | Entradas e segredos, acesso administrativo, quotas, custos e regras de proteção do Git |

Um mesmo objeto não deve ser reconciliado simultaneamente por Terraform, scripts e Argo. A [ADR de bootstrap](adrs/0001-bootstrap-remoto.md) define por que a foundation usa estado persistente CloudFormation em vez de estado Terraform local efêmero.

As credenciais iniciais são usadas apenas para criar/atualizar a foundation. Depois, OIDC permite sessões temporárias com roles distintas. O plano fica em S3 privado/KMS, com versão e hash; não é artifact do GitHub. A role de aplicação é privilegiada para provisionar infraestrutura, portanto a proteção da `main` e a revisão das permissões continuam essenciais.

Pod Identity vincula permissões S3/Secret a cluster, namespace e ServiceAccount. Isso não implementa adapters AWS nem elimina a necessidade de SDK/configuração compatíveis nas aplicações. O segredo administrativo RDS não deve ser distribuído como usuário comum. O mTLS do serviço de mídia depende da identidade do certificado validada pela aplicação; terminar TLS em um futuro mesh/proxy requer revisão desse contrato e das probes.

O CodeBuild precisa de saída HTTPS para serviços AWS, GitHub, Helm e Grafana Cloud. A regra 443 pública possui exceção de scan explícita e restrita a esse recurso; DNS aponta para o resolver privado, não há ingresso e as demais verificações continuam obrigatórias. Essa exceção deve ser revista se houver proxy/controle de egress próprio. Não há proxy adicional nesta base. Consulte a [exceção de segurança versionada](../.trivyignore.yaml).

## Observabilidade e prontidão

O collector envia OTLP ao Grafana Cloud e coleta métricas/eventos/logs Kubernetes. O bootstrap aguarda o Operator e o collector, envia uma métrica sintética, um log JSON e um span correlacionados, e consulta os três produtos da stack. Sem esses sinais, o bootstrap falha. A [documentação de observabilidade](../observability/README.md) distingue token de ingestão, token de API e o dashboard próprio do app Kubernetes Monitoring Cloud.

A prova não substitui as métricas de negócio nem a instrumentação das aplicações. Antes de habilitar os workloads, são necessárias imagens ECR/digests, profiles remotos/S3, usuários de banco/broker, segredos e certificados, probes, capacidade e testes funcionais no ambiente. O nó de sistema inicial atende a uma instalação mínima; revisar consumo e margem antes de habilitar aplicações. O grupo de extração começa em zero e precisa de capacidade explícita.

## Próximos marcos

1. Cadastrar as entradas da organização, promover esta revisão e revisar o primeiro plano real.
2. Executar foundation/provisionamento/bootstrap e comprovar os três sinais no Grafana Cloud.
3. Preparar imagens, configurações remotas e identidades/credenciais de cada aplicação.
4. Habilitar um workload por vez, revisar o diff e sincronizar manualmente.
5. Testar a jornada coordenada, falhas/retomada, rollback e uso de recursos antes de autoscaling.
6. Implementar exposição pública, alertas e demais componentes de operação conforme o escopo aprovado.

A arquitetura documenta a implementação e o caminho operacional. Não afirma recursos provisionados, autorização de gasto ou validação funcional de HML.
