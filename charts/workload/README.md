# Chart workload

O chart transforma os valores de cada aplicação em Deployment e recursos opcionais. A versão atual é 0.2.0. A configuração padrão desabilita a implantação; deployment.enabled precisa ser explícito para gerar recursos.

## Renderização local

```sh
helm lint charts/workload --namespace example-hml -f examples/api/config.yaml
helm template sample-api charts/workload --namespace example-hml -f examples/api/config.yaml
helm template sample-worker charts/workload --namespace example-hml -f examples/worker/config.yaml
```

Os exemplos usam imagens e hosts ilustrativos em example.invalid. As imagens reais precisam de repository e digest SHA-256 publicados. O namespace da execução Helm precisa corresponder a deployment.namespace. O chart não cria Namespace.

## Configuração

| Bloco | Responsabilidade |
| --- | --- |
| template | Versão exata do chart |
| deployment | Habilitação, cluster e namespace de destino |
| application | Identidade estável usada no seletor |
| image | Repositório sem tag e digest SHA-256 |
| service | Service ClusterIP opcional e porta do container |
| configMap | Variáveis de ambiente não secretas e rollout por checksum |
| route | HTTPRoute opcional, hostname, prefixo e referência ao Gateway |
| nodeSelector | Labels exigidos dos nós para agendamento |
| tolerations | Taints que o pod aceita durante o agendamento |
| resources | Solicitações e limites de CPU, memória e ephemeral-storage |
| probes | Startup, readiness e liveness explícitas, usando exec, HTTP ou TCP |
| hpa | Escala por utilização percentual de CPU |
| serviceAccount | Conta criada ou existente e anotações |
| secretRefs | Segredos existentes carregados como variáveis de ambiente |
| secretMounts | Segredos existentes montados somente para leitura |
| scratch | Volume temporário emptyDir com caminho e limite |
| terminationGracePeriodSeconds | Prazo de encerramento do pod |

Os valores desconhecidos são rejeitados pelo schema. As chaves de configMap.data seguem nomes de variáveis de ambiente, pois são injetadas por envFrom. Os valores de ConfigMap são strings; segredos são referenciados pelo nome. O chart não interpreta templates dentro dos valores.

O nome dos recursos deriva do release Helm; application.name participa do seletor e deve permanecer estável entre atualizações. Quando HPA está habilitado, o Deployment omite replicas. O HPA exige requests.cpu e acesso à API de métricas. Os valores de recursos e disco dos exemplos são ilustrativos e precisam de medição por aplicação.

A exposição exige service.enabled e um Gateway existente. O controlador Gateway API, seus CRDs e o Gateway são componentes externos ao chart. O operador do Gateway precisa autorizar as rotas do namespace da aplicação e fornecer o listener HTTPS e certificado quando aplicável. HTTPRoute não representa um recurso OpenShift Route.

Os containers usam usuário não root, filesystem somente leitura, capabilities removidas e seccomp RuntimeDefault. A imagem deve suportar esse contrato e escrever nos caminhos temporários declarados. O chart não fixa UID e configura fsGroup 2000 para permitir escrita pelo grupo nos volumes montados. O token de ServiceAccount fica desmontado por padrão; integrações de identidade que precisem de token projetado exigirão uma extensão validada do chart.

Alterações no conteúdo de ConfigMap provocam rollout. Alterações em segredos externos dependem do mecanismo de rotação e do recarregamento suportado pela aplicação. Leases, drain e recuperação de processamento continuam sob responsabilidade do ciclo de execução.

## Agendamento e armazenamento temporário

nodeSelector e tolerations são opcionais e ficam vazios por padrão. Uma toleration permite usar um nó com o taint correspondente; nodeSelector restringe quais nós podem receber o pod. O exemplo worker combina os dois campos para selecionar o grupo de extração. Se esse grupo estiver sem capacidade e nenhum autoscaler estiver configurado, o pod aguarda agendamento.

resources.requests.ephemeral-storage participa do dimensionamento do pod e resources.limits.ephemeral-storage limita o armazenamento efêmero do container. scratch.sizeLimit configura somente o volume emptyDir. Logs e a camada gravável também consomem armazenamento efêmero. Os valores devem ser dimensionados em conjunto, usando medições reais.

O schema valida os nomes de labels e tolerations e exige quantidades positivas de ephemeral-storage. Comparações entre requests, limits e scratch com unidades distintas dependem da validação Kubernetes e das verificações adicionais da plataforma. Nenhum autoscaler ou alteração de capacidade dos nós é executado pelo chart.
