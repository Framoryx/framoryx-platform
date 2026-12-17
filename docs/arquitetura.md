# Organização da plataforma

## Responsabilidades

A plataforma fornece templates de implantação, políticas do GitOps e a futura infraestrutura compartilhada. Cada aplicação mantém seu `deploy/config.yaml` no próprio repositório e escolhe a versão do template. Os valores sobrescrevem ConfigMap, exposição, recursos, probes e HPA conforme o contrato do chart.

A plataforma descobre aplicações pela convenção GitHub descrita em [descoberta GitOps](../gitops/README.md). Os manifests centrais conhecem a organização e as permissões do ambiente. Não há catálogo fixo de serviços neste repositório.

## Decisões confirmadas

- Amazon EKS como plataforma Kubernetes.
- Um cluster inicial mínimo, identificado por `hml-1`, com o contrato preparado para registrar outros destinos.
- Amazon MQ com RabbitMQ para mensageria.
- Configurações de implantação mantidas junto de cada aplicação, com templates Helm compartilhados.

A preparação de múltiplos destinos não estabelece uma malha de serviços, comunicação entre clusters ou failover. Conta, região, rede, capacidade e orçamento ainda precisam ser definidos antes do provisionamento.

## Entrega desta etapa

O chart `charts/workload` versão `0.1.0` descreve os recursos de uma aplicação. Os exemplos genéricos em `examples/` permitem conferir perfis de API e worker. Os recursos em `gitops/hml/` preparam a descoberta e limitam as Applications ao projeto e destino autorizados.

A exposição usa `HTTPRoute` da Gateway API quando habilitada. O Gateway e seu controlador pertencem à plataforma e precisam ser instalados separadamente. O chart cria os recursos do workload no namespace fornecido pelo Argo CD e referencia Secrets externos. Namespace, credenciais e recursos de cluster são responsabilidade administrativa.

Os arquivos podem ser renderizados e validados localmente antes da criação de AWS ou instalação em um cluster. A validação estática não comprova conectividade, permissões ECR, disponibilidade de métricas, emissão de certificados ou recuperação de processamento.

## Fluxo de entrega

A CI da aplicação valida o código, publica a imagem no ECR e propõe a atualização do digest em seu arquivo de configuração. O Argo CD combina a configuração com a versão fixada do chart compartilhado.

O bootstrap inicial de HML usa a branch padrão das aplicações como origem da configuração, com sincronização manual. O ApplicationSet fixa no SHA descoberto tanto a leitura do arquivo quanto a origem dos values. A versão do chart aponta para uma tag `workload-<versão>` da plataforma, que deve ser publicada e protegida antes da adesão. A entrega atual ainda não publicou essa tag nem habilitou a descoberta em um Argo CD real.

A promoção entre ambientes deve reutilizar o digest aprovado. Publicação de imagens, atualização automática de digest e o fluxo de produção serão implementados separadamente para evitar loops de pipeline e sobrescrita entre entregas concorrentes.

## Infraestrutura e operação pendentes

A [base Terraform HML](../terraform/README.md) descreve rede, EKS, PostgreSQL, Amazon MQ, S3 e ECR. Sua validação usa planos simulados; o provisionamento ainda depende de conta, parâmetros e revisão de custo. O bootstrap instala o GitOps e registra destinos. Argo CD passa a reconciliar somente os recursos Kubernetes sob sua responsabilidade. Cada recurso terá um responsável para evitar reconciliação concorrente.

Permanecem pendentes a conta/região, VPC e conectividade, ECR, PostgreSQL, Amazon MQ, S3, DNS, entrada pública, certificados, segredos e limites de custo. O estado remoto do Terraform e suas permissões precisam de desenho próprio.

A instrumentação existente dos serviços e sua observabilidade operacional precisam ser verificadas no ambiente. O mTLS do serviço de mídia exige identidade do certificado validada pela aplicação e uma estratégia compatível para probes. Um futuro proxy/mesh que termine TLS pode mudar essa identidade e requer revisão do contrato.

A escala dos workers depende do ciclo de consumo, concorrência, lease, ACK e recuperação. Aumentar réplicas exige evidência de capacidade e preservação dos trabalhos aceitos. A imagem atual do worker e o estado do auth devem ser avaliados antes de habilitar seus workloads em HML.

## Referências

- [Uso do chart](helm.md)
- [Descoberta e permissões GitOps](../gitops/README.md)
