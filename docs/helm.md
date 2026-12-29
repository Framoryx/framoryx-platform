# Configuração de workloads

Cada aplicação mantém um arquivo `deploy/config.yaml`. A plataforma publica um chart comum e seu schema; a CI deve validar o arquivo contra a mesma versão do chart selecionada em `template.version`.

## Organização do arquivo

| Seção | Responsabilidade |
| --- | --- |
| `template` | Versão do chart compartilhado |
| `deployment` | Habilitação, nome do cluster e namespace autorizados |
| `application` | Nome Kubernetes da aplicação |
| `image` | Repositório da imagem e digest SHA-256 imutável |
| `replicaCount` | Réplicas quando HPA está desabilitado |
| `service` | Service interno e porta do workload |
| `configMap` | Dados de configuração sem segredos |
| `route` | Exposição HTTP por Gateway API |
| `resources` | Solicitações e limites de CPU, memória e armazenamento temporário |
| `nodeSelector` | Labels obrigatórios dos nós elegíveis |
| `tolerations` | Taints que o pod pode tolerar |
| `probes` | Startup, readiness e liveness conforme o processo |
| `hpa` | Réplicas e alvo de CPU quando habilitado |
| `serviceAccount` | Identidade Kubernetes do workload |
| `secretRefs` | Secrets externos consumidos como variáveis |
| `secretMounts` | Secrets externos montados como arquivos |
| `scratch` | Armazenamento temporário do pod |
| `terminationGracePeriodSeconds` | Prazo Kubernetes para encerramento |

O schema rejeita propriedades desconhecidas. Configurações específicas precisam de extensão explícita do contrato. Os dados do ConfigMap são strings e não executam templates Helm. Valores de senha, tokens, chaves e certificados devem permanecer em Secrets externos ao Git.

## Validação local

Exemplos genéricos ficam em `examples/api/config.yaml` e `examples/worker/config.yaml`. Com Helm disponível, valide o chart e renderize um arquivo de values:

```sh
helm lint charts/workload --strict --namespace example-hml -f examples/api/config.yaml
helm template example-api charts/workload --namespace example-hml -f examples/api/config.yaml
```

Para conferir uma aplicação de outro checkout, substitua o caminho do arquivo e use o nome e namespace correspondentes. Os comandos somente produzem manifests ou verificam sua geração. A instalação real exige um cluster e os recursos externos configurados.

`deployment.enabled: false` mantém o workload sem recursos renderizados. Ao adotar a plataforma, substitua os valores ilustrativos por imagem/digest aprovados, configure os Secrets referenciados e então habilite a implantação por revisão. Desabilitar um workload já implantado exige revisar o diff do Argo CD; esse campo não constitui uma pausa operacional do controlador.

## Escolhas operacionais

Quando `hpa.enabled` estiver ativo, o HPA controla as réplicas e o Deployment deve omitir `spec.replicas`. O alvo por utilização de CPU depende de requests de CPU e da API de métricas do cluster. Os valores de capacidade precisam ser medidos por aplicação; os exemplos não representam dimensionamento aprovado para HML.

Mudanças no ConfigMap gerenciado alteram o checksum no pod e geram rollout. Secrets externos precisam de um procedimento de rotação e recarga compatível com a aplicação; seu conteúdo não participa do checksum do chart.

Rotas dependem de Gateway API, controlador e Gateway preexistentes. Uma rota para Gateway de outro namespace precisa ser permitida pelo Gateway. Os serviços internos podem manter `route.enabled: false`; o BFF habilitará exposição quando seu contrato e hostname estiverem definidos.

Probes de uma API devem corresponder aos endpoints e protocolos existentes. Um worker sem endpoint de saúde deve omitir probes HTTP até oferecer uma verificação apropriada. O listener mTLS exige desenho de probes compatível antes da ativação.

O volume temporário acompanha a vida do pod. Downloads, frames ou arquivos de extração que precisem sobreviver a reinícios dependem da estratégia de recuperação e armazenamento definida na aplicação.

## Versionamento

A atualização de `template.version` é uma alteração revisável na aplicação. A tag Git correspondente da plataforma deve existir e ser imutável. A mudança do digest da imagem não modifica a versão do chart.

Nesta entrega, empacotamento em OCI/ECR e atualização automática de digest ainda não estão configurados. A referência Git usada pelo bootstrap do Argo CD permite validar a organização antes dessa automação.

## Validação nas aplicações

A plataforma oferece o workflow reutilizável `.github/workflows/validate-config.yml`. Cada aplicação deve chamar uma revisão fixa e fornecer o mesmo SHA em `platform-ref`. O input `config-path` usa `deploy/config.yaml` por padrão. A validação usa o chart dessa revisão, verifica o schema e renderiza a configuração com deployment.enabled=true somente em memória. Nenhum comando apply é executado.

Use `scripts/validate-config.py` para validar localmente um arquivo externo ao repositório. Esse comando exige Helm no PATH e a dependência Python fixada em `scripts/requirements.txt`.


## Agendamento no chart 0.2.0

NodeSelector é um mapa de labels, e tolerations é uma lista de tolerâncias Kubernetes. Ambos têm valores vazios por padrão. O seletor restringe os nós elegíveis; a tolerância permite o taint indicado, mas depende também de labels, capacidade e demais condições do scheduler.

O exemplo worker usa framoryx.io/workload=extraction e tolerância Equal/NoSchedule. Essa convenção corresponde ao grupo de extração da base Terraform HML nos repositórios de infraestrutura. A escolha dos grupos não depende de catálogo de aplicações na plataforma.

O grupo começa com desired_size zero e não possui autoscaler instalado. Antes de habilitar um workload que o selecione, aumente a capacidade por revisão do Terraform. Nenhum aumento de recursos é realizado por esta alteração de values.

Resources.requests e resources.limits aceitam ephemeral-storage. O scheduler usa a solicitação de disco na escolha do nó. O consumo contabilizado pode incluir logs, camada gravável e emptyDir em disco. Scratch.sizeLimit limita o volume e precisa caber na capacidade disponível e nos limites do pod. O schema verifica representação e tipos; a API Kubernetes e o scheduler verificam as condições efetivas do ambiente.

Os exemplos de 1 GiB solicitado, 2 GiB de limite total e scratch de 1 GiB são referências de teste. Seu uso não garante conclusão de uma extração de tamanho arbitrário. Limite excedido ou pressão de disco podem provocar eviction, com perda do armazenamento temporário.

Valores anteriores que não utilizam agendamento podem adotar 0.2.0 atualizando template.version e mantendo os novos campos vazios. Aplicações ainda fixadas em 0.1.0 devem continuar usando sua revisão de chart/validador. A atualização de valores e revisão da CI deve ser feita em conjunto. A tag de release workload-0.2.0 ainda depende da etapa de publicação.
