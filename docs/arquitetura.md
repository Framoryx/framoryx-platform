# Organização da plataforma

## Responsabilidades

A plataforma fornece templates de implantação, políticas do GitOps e o código da infraestrutura compartilhada. Cada aplicação mantém seu `deploy/config.yaml` no próprio repositório e escolhe a versão do template. Os valores sobrescrevem ConfigMap, exposição, recursos, probes e HPA conforme o contrato do chart.

A plataforma descobre aplicações pela convenção GitHub descrita em [descoberta GitOps](../gitops/README.md). Os manifests centrais conhecem a organização e as permissões do ambiente. Não há catálogo fixo de serviços neste repositório.

## Decisões confirmadas

- Amazon EKS como plataforma Kubernetes.
- Um cluster inicial mínimo, identificado por `hml-1`, com o contrato preparado para registrar outros destinos.
- Amazon MQ com RabbitMQ para mensageria.
- Configurações de implantação mantidas junto de cada aplicação, com templates Helm compartilhados.

A preparação de múltiplos destinos não estabelece uma malha de serviços, comunicação entre clusters ou failover. Conta, região, rede, capacidade e orçamento ainda precisam ser definidos antes do provisionamento.

## Entrega desta etapa

O chart `charts/workload` versão `0.2.0` descreve os recursos de uma aplicação. Os exemplos genéricos em `examples/` permitem conferir perfis de API e worker. Os recursos em `gitops/hml/` preparam a descoberta e limitam as Applications ao projeto e destino autorizados.

A exposição usa `HTTPRoute` da Gateway API quando habilitada. O Gateway e seu controlador pertencem à plataforma e precisam ser instalados separadamente. O chart cria os recursos do workload no namespace fornecido pelo Argo CD e referencia Secrets externos. Namespace, credenciais e recursos de cluster são responsabilidade administrativa.

Os arquivos podem ser renderizados e validados localmente antes da criação de AWS ou instalação em um cluster. A validação estática não comprova conectividade, permissões ECR, disponibilidade de métricas, emissão de certificados ou recuperação de processamento.

## Fluxo de entrega

O fluxo pretendido é: a CI da aplicação valida o código, publica a imagem no ECR e propõe uma atualização revisável do digest no próprio arquivo de configuração. Atualmente há validação do contrato e builds/scans locais nas aplicações; publicação ECR e atualização automática do digest ainda não estão implementadas. Após bootstrap e adesão, o Argo CD combinará os values da aplicação com a versão fixada do chart compartilhado.

O bootstrap inicial de HML usa a branch padrão das aplicações como origem da configuração, com sincronização manual. O ApplicationSet fixa no SHA descoberto tanto a leitura do arquivo quanto a origem dos values. A versão do chart aponta para uma tag `workload-<versão>` da plataforma, que deve ser publicada e protegida antes da adesão. A entrega atual ainda não publicou essa tag nem habilitou a descoberta em um Argo CD real.

A promoção entre ambientes deve reutilizar o digest aprovado. Publicação de imagens, atualização automática de digest e o fluxo de produção serão implementados separadamente para evitar loops de pipeline e sobrescrita entre entregas concorrentes.

## Infraestrutura e operação pendentes

A [base Terraform HML](../terraform/README.md) descreve rede, EKS, PostgreSQL, Amazon MQ, S3 e ECR. Sua validação usa planos simulados; o provisionamento ainda depende de conta, parâmetros e revisão de custo. O bootstrap instala o GitOps e registra destinos. Argo CD passa a reconciliar somente os recursos Kubernetes sob sua responsabilidade. Cada recurso terá um responsável para evitar reconciliação concorrente.

Conta/região, conectividade administrativa, nomes globais, versões disponíveis, orçamento e credenciais precisam ser preenchidos e revisados antes de um plano real. VPC, ECR, PostgreSQL, Amazon MQ e S3 já têm módulos, sem recursos provisionados. DNS, entrada pública, certificados e entrega de segredos ainda exigem implementação operacional. O backend S3/KMS e lockfile estão modelados em Terraform; permissões e guarda/migração do estado inicial precisam ser efetivadas pelo operador.

A instrumentação existente dos serviços e sua observabilidade operacional precisam ser verificadas no ambiente. O mTLS do serviço de mídia exige identidade do certificado validada pela aplicação e uma estratégia compatível para probes. Um futuro proxy/mesh que termine TLS pode mudar essa identidade e requer revisão do contrato.

A escala dos workers depende do ciclo de consumo, concorrência, lease, ACK e recuperação. Aumentar réplicas exige evidência de capacidade e preservação dos trabalhos aceitos. A jornada técnica de extração coordenada já tem prova local no kind no repositório da aplicação; isso não comprova integração com Amazon MQ/S3, IAM, capacidade ou certificados de HML. Cada aplicação precisa satisfazer seus critérios de prontidão antes de habilitar seu workload.

## Referências

- [Uso do chart](helm.md)
- [Descoberta e permissões GitOps](../gitops/README.md)


## Estado e limites da arquitetura

| Capacidade | Estado no repositório | Evidência ou limite |
| --- | --- | --- |
| Contrato de workload | Implementado, chart 0.2.0 | Schema estrito, templates, exemplos e testes |
| Terraform HML | Implementado em código | Planos simulados; sem conta provisionada |
| Descoberta GitOps | Manifests preparados | AppProject e ApplicationSet; sem controlador real validado |
| Multicluster | Contrato e mapa Terraform | GitOps autoriza apenas hml-1; registrar e autorizar destinos adicionais |
| Entrega de imagem | Pendente | ECR modelado; publicação e PR de digest não automatizadas |
| Operação AWS | Pendente | IAM por workload, segredos, certificados, entrada e observabilidade |
| Autoscaling | HPA opcional no chart | API de métricas externa; KEDA/VPA e autoscaling de nós não instalados |

A implantação local das aplicações usa manifests próprios de laboratório. Não é uma instalação do chart no EKS e não valida os caminhos privados da AWS. A descrição abaixo representa a separação de responsabilidades; não afirma que os componentes estejam em execução.

### Contexto e containers da plataforma

```mermaid
flowchart LR
    Owner["Responsáveis pelas aplicações"] --> AppRepo["Repositório de aplicação
deploy/config.yaml e código"]
    Admin["Operação da plataforma"] --> PlatformRepo["Repositório de plataforma
Helm, Terraform e GitOps"]
    AppRepo --> Validation["CI de validação
contrato, testes e segurança"]
    PlatformRepo --> Validation
    PlatformRepo --> IaC["Terraform HML
código validado com mocks"]
    IaC -. "plano e apply futuros" .-> AWS["Recursos AWS de HML"]
    AppRepo -. "descoberta futura" .-> Argo["Argo CD / ApplicationSet
bootstrap pendente"]
    PlatformRepo -. "chart por tag imutável" .-> Argo
    Argo -. "sincronização manual após bootstrap" .-> K8s["Workloads no EKS"]
```

As setas contínuas representam relações presentes no código ou na validação; as pontilhadas representam integrações operacionais ainda pendentes. Repositórios são descobertos por convenção, sem lista de aplicações na plataforma.

### Topologia HML modelada, ainda não provisionada

```mermaid
flowchart TB
    Operator["Operação
acesso administrativo privado"] -.-> EKS
    subgraph Account["Conta e região AWS a configurar"]
        State["Backend S3 + KMS
bootstrap e estado restrito"]
        ECR["ECR
nomes fornecidos por entrada"]
        Files["S3 de arquivos
sem expiração automática"]
        subgraph Network["VPC e zonas configuradas"]
            NAT["NAT compartilhado por padrão
NAT por zona opcional"]
            subgraph EKS["EKS por entrada do mapa clusters"]
                Control["Controle privado
hml-1 inicial"]
                System["Grupo de sistema
capacidade inicial ilustrativa"]
                Extraction["Grupo de extração
desejado zero; sem autoscaler"]
            end
            DB["RDS PostgreSQL privado
Single-AZ inicial"]
            MQ["Amazon MQ RabbitMQ privado
SINGLE_INSTANCE inicial"]
        end
        DBSecret["Secrets Manager
senha administrativa RDS"]
    end
    EKS --> DB
    EKS --> MQ
    EKS -. "IAM por workload pendente" .-> Files
    EKS -. "publicação e acesso a validar" .-> ECR
    EKS --> NAT
    DB --> DBSecret
```

Todos os clusters do root HML compartilham VPC, banco, broker e buckets. Configurar múltiplas zonas não torna os defaults Single-AZ/SINGLE_INSTANCE altamente disponíveis. Não há balanceamento entre clusters, service mesh, WAF, NLB ou API Gateway implementado nesta base.

### Ownership e fronteiras

| Responsável | Recursos e decisões |
| --- | --- |
| Terraform | Rede, EKS, grupos de nós, serviços de dados, ECR e estado remoto |
| Administração/bootstrap | Credenciais, destinos Argo, namespaces, controlador/CRDs, Gateway, políticas e identidade AWS |
| Argo CD após bootstrap | Recursos namespaced permitidos pelo AppProject e gerados pelo chart |
| Aplicação | Imagem/digest, configuração sem segredos, orçamento, probes, ciclo de execução e recuperação |

Um mesmo recurso não deve ser reconciliado simultaneamente por Terraform, scripts manuais e Argo CD. O token Kubernetes fica desmontado por padrão no chart; identidade de workload e seus tokens projetados exigem uma extensão validada, não apenas uma annotation de ServiceAccount.

## Critérios antes do primeiro deploy

1. Revisar conta, região, versões, disponibilidade regional, custos e plano real.
2. Preparar backend/lock e acesso privado de administração, com estado protegido.
3. Provisionar dependências e identidades mínimas por workload, sem distribuir credenciais administrativas às aplicações.
4. Publicar e proteger a tag do chart escolhido e publicar imagens verificadas por digest.
5. Instalar Argo CD, registrar/autorizar destino, configurar leitura Git e revisar descoberta opt-in.
6. Configurar segredos, certificados, capacidade, probes e, quando necessário, Gateway/API de métricas.
7. Revisar o diff e sincronizar manualmente; comprovar conectividade, telemetria, recuperação e rollback no ambiente.

A arquitetura acima documenta o código existente e o caminho operacional previsto. Não aprova provisionamento, gasto, exposição pública ou habilitação de autoscalers.
