# Descoberta das aplicações

O bootstrap em `hml/` contém um AppProject e um ApplicationSet para Argo CD. O catálogo de aplicações é descoberto na organização GitHub; nenhum serviço é listado nos manifests da plataforma.

Este material prepara a configuração do controlador. A integração ainda precisa ser verificada em um Argo CD real, com as versões e permissões escolhidas para o ambiente. Os manifests não criam cluster, namespace, credenciais, Gateway, CRDs ou a instalação do Argo CD.

## Convenção

O ApplicationSet consulta a branch padrão dos repositórios da organização Framoryx. Um repositório participa quando possui o topic exato `framoryx-deploy` e o arquivo `deploy/config.yaml` nessa branch. Atribuir o topic deve ficar sob controle dos responsáveis pela plataforma. Não é necessário adicionar o nome do repositório neste projeto.

O gerador SCM fornece URL, nome e branch; o gerador Git lê o arquivo dessa aplicação. O template combina dois sources: o chart compartilhado deste repositório e os values da aplicação. A versão `template.version` seleciona uma tag `workload-<versão>` da plataforma. A tag precisa existir e ser protegida contra alterações antes da adesão de uma aplicação. O chart atual é 0.2.0; configurações ainda em 0.1.0 precisam da revisão compatível. As tags de release precisam ser publicadas e protegidas na etapa de adesão; não se deve assumir sua existência a partir de `Chart.yaml`.

A branch padrão é a origem efetiva de HML neste primeiro recorte. Alterar configurações em uma branch de feature permite validação na CI, mas não altera o estado observado pelo ApplicationSet. A promoção para produção terá um fluxo próprio antes de ser habilitada.

## Pré-requisitos de HML

1. Instalar Argo CD com o ApplicationSet controller e registrar o cluster de destino com o nome `hml-1`.
2. Criar o namespace `framoryx-hml` e aplicar as políticas de acesso e rede do ambiente.
3. Disponibilizar no namespace `argocd` o Secret externo `github-discovery`, chave `token`, com acesso de leitura à organização. Esse Secret não está versionado. O acesso Git do repo-server é separado e também precisa ser configurado quando os repositórios forem privados.
4. Publicar e proteger a tag da versão do chart e validar a renderização do arquivo da aplicação.
5. Preencher imagem/digest reais e configurar os Secrets referenciados, a identidade AWS necessária e as dependências externas.
6. Instalar Gateway API e seu controlador apenas se houver HTTPRoute habilitada. O Gateway deve permitir o vínculo da rota do namespace da aplicação.
7. Aplicar os recursos de `hml/`, conferir a Application gerada e sincronizar manualmente após revisar o diff.

O AppProject é fixo em `framoryx-hml`; o arquivo da aplicação não escolhe projeto. O único destino permitido é o cluster registrado como `hml-1` e o namespace `framoryx-hml`. Não há criação automática de namespace. A preparação multicluster consiste em manter o nome do destino no contrato e a permissão na plataforma; novos destinos precisam de registro e revisão administrativa. Este recorte não configura mesh ou failover entre clusters.

## Permissões e confiança

O projeto permite Deployment, Service, ConfigMap, ServiceAccount, HorizontalPodAutoscaler e HTTPRoute. Recursos de cluster e criação de Secret/RBAC não são autorizados pelo projeto. Apenas administradores devem editar ApplicationSets, AppProjects e o cadastro de clusters.

O projeto limita a sincronização, mas não substitui RBAC Kubernetes, políticas de admissão e NetworkPolicy. Os workloads neste namespace pertencem ao mesmo domínio de confiança. Pods podem referenciar Secrets existentes no namespace; a ausência de Secret na lista de recursos sincronizáveis não impede essa referência. Se precisarmos de isolamento entre equipes ou aplicações, precisaremos de namespaces e políticas separados.

A integração com IAM exige permissões externas específicas por ServiceAccount. Anotações da aplicação não devem ampliar o vínculo IAM autorizado pelo operador.

## Sincronização e remoção

A sincronização é manual nesta entrega. Não há auto-sync, auto-prune ou CreateNamespace. `FailOnSharedResource=true` impede uma sincronização de assumir recursos já rastreados por outra Application.

`deployment.enabled: false` faz o chart produzir um estado desejado vazio; a Application ainda pode ser criada pela descoberta. Esse campo não suspende o controlador e não remove recursos já implantados por si só. Uma sincronização manual com prune pode remover recursos de uma implantação anterior, portanto o diff precisa ser revisado ao desabilitar o workload.

`preserveResourcesOnDeletion: true` preserva os workloads quando a Application é removida pelo ApplicationSet, inclusive após retirar o topic ou o arquivo da descoberta. Desativação e limpeza do ambiente exigem procedimento explícito para evitar recursos abandonados ou exclusões acidentais.

## Referências

- [SCM Provider generator](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Generators-SCM-Provider/)
- [Matrix generator](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Generators-Matrix/)
- [Applications com múltiplas origens](https://argo-cd.readthedocs.io/en/stable/user-guide/multiple_sources/)
- [Permissões de projetos](https://argo-cd.readthedocs.io/en/stable/user-guide/projects/)


## Fluxo de mudança e promoção

```mermaid
sequenceDiagram
    participant A as Repositório da aplicação
    participant C as CI
    participant P as Plataforma versionada
    participant E as ECR futuro
    participant G as Argo CD futuro
    participant K as EKS futuro
    A->>C: Alteração de config ou imagem
    C->>P: Obter revisão fixa do chart e schema
    C->>C: Validar e renderizar sem apply
    Note over C,E: Publicação e PR de digest ainda pendentes
    C-->>E: Fluxo futuro de publicação da imagem validada
    Note over A,G: Bootstrap e permissões ainda pendentes
    G-->>A: Descobrir topic e arquivo na branch padrão
    G-->>A: Fixar SHA da configuração e values
    G-->>P: Ler chart pela tag da versão escolhida
    G-->>K: Sincronizar manualmente após revisão do diff
```

O diagrama apresenta o contrato pretendido, não uma pipeline de deploy já executável. A CI atual valida/renderiza e empacota o chart, mas não publica imagens, não abre PR de digest e não instala Argo CD. Promover código entre branches também não altera a origem de HML: o gerador usa a branch padrão e os destinos permitidos pelo AppProject.
