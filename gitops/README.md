# Descoberta das aplicações

A plataforma descobre aplicações pela organização GitHub, sem catálogo fixo de serviços. O [bootstrap](../docs/delivery.md) instala um Argo CD por cluster e gera AppProject/ApplicationSet a partir do inventário entregue pela foundation. Não há manifestos estáticos concorrentes em [hml/](hml/README.md).

A implementação está pronta para a primeira execução; a integração com GitHub, API server e Git privado ainda precisa da evidência desse ambiente. Testes/renderização não comprovam a descoberta real.

## Convenção e versões

O ApplicationSet consulta a branch padrão dos repositórios da organização do repositório de plataforma. Participam os repositórios com o topic exato `framoryx-deploy` e o arquivo `deploy/config.yaml`. Atribuir esse topic deve ficar sob controle dos responsáveis pela plataforma.

O gerador SCM descobre o SHA; o gerador Git lê o arquivo nesse mesmo SHA. O template combina o chart compartilhado, pela tag `workload-<template.version>`, com os values da aplicação fixados no SHA descoberto. O bootstrap aceita as versões declaradas em [kubernetes/charts.json](../kubernetes/charts.json), atualmente `0.1.0` e `0.2.0`. O workflow manual **Publicar versões do chart de workload** publica as referências de [kubernetes/workload-releases.json](../kubernetes/workload-releases.json) somente neste repositório, na `main`, quando seus commits pertencem ao histórico aprovado e sem sobrescrever tags existentes. Proteja as tags `workload-*` contra alteração/remoção.

O bootstrap seleciona apenas `deployment.enabled: true`, o alias do cluster local e namespaces/versões autorizados. Portanto, uma configuração desabilitada não gera uma nova Application nesse caminho automatizado.

A branch padrão é a origem efetiva de HML neste recorte. Uma alteração apenas em feature/develop valida a configuração na CI, mas não altera a origem observada se a branch padrão for outra. Produção e promoção entre ambientes terão fluxo próprio. Publicação de imagens ECR e PRs automáticas de digest continuam fora da implementação atual.

## Bootstrap e permissões

Por cluster, o processo instala o chart Argo fixado por versão/checksum, cria os namespaces `argocd` e `observability` e os namespaces aprovados pela foundation para aquele cluster, por padrão `framoryx-hml`. Registra o cluster local pelo alias, como `hml-1`, sem acesso cruzado aos outros clusters. O AppProject `framoryx-hml` só permite esse destino e os namespaces aprovados. A lista não é derivada das identidades IAM dos workloads.

O Secret `github-discovery` fornece o token de SCM. Outro Secret do tipo `repo-creds` entrega leitura de Git privado ao repo-server, para a organização autorizada. Ambos são criados fora do Git e recebem `GITHUB_DISCOVERY_TOKEN` via Secrets Manager/CodeBuild. O token precisa de leitura persistente dos repositórios participantes; o `GITHUB_TOKEN` de uma execução não é adequado.

Argo fica ClusterIP, sem Ingress, admin padrão, usuário anônimo ou Dex. A administração requer Kubernetes/RBAC e conectividade autorizada à VPC; o modo `argocd --core` pode operar por esse caminho. O bootstrap não fornece login público nem senha padrão.

O projeto permite os recursos de workload: Deployment, Service, ConfigMap, ServiceAccount e HorizontalPodAutoscaler; HTTPRoute só é autorizado quando sua API existe no cluster. Não permite recursos de cluster, Secret ou RBAC. Gateway API/controlador e o Gateway precisam ser instalados em etapa própria antes de habilitar uma rota.

A lista do projeto limita a sincronização, mas não substitui RBAC Kubernetes, políticas de admissão ou NetworkPolicy. Pods podem referenciar Secrets existentes em seu namespace; a ausência de Secret na lista não impede essa referência. Workloads do mesmo namespace compartilham seu domínio de confiança.

A identidade AWS usa uma associação Pod Identity criada pelo `framoryx-infra-services` para cluster/namespace/ServiceAccount, com permissões explícitas e somente em namespace aprovado. A configuração da aplicação não pode ampliar esse vínculo apenas com annotations. O namespace autorizado no AppProject também não concede, por si só, permissões AWS.

## Adesão de uma aplicação

1. Publicar a imagem verificada no ECR e preencher o digest real no `deploy/config.yaml`.
2. Selecionar uma versão de chart publicada e validar o contrato usando a CI reutilizável.
3. Configurar dependências, credenciais, certificados, probes e capacidade. Solicitar serviços AWS e identidade ao `framoryx-infra-services` quando necessários.
4. Confirmar que o alias/namespace existem e estão aprovados pela foundation; um novo namespace exige mudança revisada na foundation e novo bootstrap. Preparar Gateway/controlador somente se a rota for necessária.
5. Revisar `deployment.enabled`, atribuir o topic de adesão e promover o arquivo à branch padrão.
6. Conferir a Application gerada, revisar seu diff e sincronizar manualmente. Verificar conectividade, logs/métricas/traces e comportamento funcional.

## Sincronização e remoção

Não há auto-sync, auto-prune ou CreateNamespace no fluxo de workloads. `FailOnSharedResource=true` impede que uma sincronização assuma recursos já rastreados por outra Application. Recursos administrativos são instalados pelo bootstrap, não por Applications de produto.

O ApplicationSet usa `create-update` e preservação de recursos na remoção. Retirar topic, arquivo ou `deployment.enabled` não deve ser usado como procedimento de limpeza automática: uma Application já existente pode permanecer e seus workloads também. Desativar e remover exige revisão explícita da Application, do diff e da política de prune. O chart com `deployment.enabled: false` produz estado vazio, mas só haverá remoção quando um procedimento explícito a executar.

## Fluxo de mudança

```mermaid
sequenceDiagram
    participant A as Repositório da aplicação
    participant C as CI
    participant P as Plataforma versionada
    participant E as ECR
    participant G as Argo CD por cluster
    participant K as EKS
    A->>C: Alteração de config ou imagem
    C->>P: Validar chart e schema fixados
    Note over C,E: Publicação e PR de digest das aplicações pendentes
    C-->>E: Publicação futura da imagem verificada
    G->>A: Descobrir topic e config na branch padrão
    G->>A: Fixar SHA dos values e conferir filtros
    G->>P: Ler chart pela tag publicada
    Note over G,K: Sincronização manual após revisão do diff
    G->>K: Reconciliar recursos autorizados
```

O diagrama representa o código e as fronteiras de entrega; não afirma que os componentes já estão em execução. O workflow de plataforma instala Argo, mas não publica as imagens de produto nem sincroniza seus workloads automaticamente.

## Referências

- [SCM Provider generator](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Generators-SCM-Provider/)
- [Matrix generator](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Generators-Matrix/)
- [Applications com múltiplas origens](https://argo-cd.readthedocs.io/en/stable/user-guide/multiple_sources/)
- [Permissões de projetos](https://argo-cd.readthedocs.io/en/stable/user-guide/projects/)
