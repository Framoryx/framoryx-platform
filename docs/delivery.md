# Contrato de entrega com a foundation

## Escopo

Este documento descreve o que o `framoryx-platform` entrega aos repositórios de infraestrutura e o que espera receber deles. Provisionamento AWS, IAM, estados Terraform, variáveis e segredos da conta são operados por [framoryx-infra-foundation](https://github.com/Framoryx/framoryx-infra-foundation) e [framoryx-infra-services](https://github.com/Framoryx/framoryx-infra-services). A infraestrutura ainda não foi aplicada; nenhum passo abaixo foi executado em conta real.

## Fluxo entre repositórios

1. **Platform publica versões do chart.** Na `main`, o workflow manual **Publicar versões do chart de workload** cria as tags `workload-<versão>` declaradas em [kubernetes/workload-releases.json](../kubernetes/workload-releases.json). O script recusa outro repositório, outro remoto, outra branch, disparo não manual, commits fora do histórico da `main` e tags existentes apontando para outra revisão. Proteja `workload-*` contra alteração e remoção. O workflow não acessa AWS.
2. **Foundation provisiona a base.** A foundation cria rede, clusters privados e o projeto CodeBuild com estado próprio. Ela governa a lista de namespaces aprovados por cluster, com `framoryx-hml` como padrão, e publica essa lista como contrato não sensível.
3. **Foundation fixa a revisão da plataforma.** A foundation mantém, em arquivo versionado próprio, o SHA completo de 40 caracteres do `framoryx-platform`. Antes de qualquer mutação, o workflow faz checkout desse SHA e confirma que ele pertence ao histórico de `origin/main`.
4. **Foundation gera o inventário e o bundle.** A foundation monta o inventário descrito abaixo e executa `python3 scripts/package-bundle.py --inventory <arquivo> --output <arquivo fora do checkout>`. O script valida o inventário, confirma que `platform.commit` é o commit do checkout, recusa alterações locais nos arquivos empacotados e devolve um JSON com `sha256`, `size`, `entrypoint` e os commits envolvidos.
5. **CodeBuild executa o bootstrap.** A foundation envia o bundle ao S3 de artefatos e repassa chave, VersionId e SHA-256 ao CodeBuild privado. O build confere o checksum, extrai somente arquivos regulares e executa `python3 scripts/bootstrap-kubernetes.py --inventory /tmp/platform/inventory.json`.
6. **Services compõe os serviços das aplicações.** O `framoryx-infra-services` cria os serviços AWS e as identidades Pod Identity solicitados por configuração revisada. Ele consome as saídas não sensíveis da foundation publicadas em S3, sem `terraform_remote_state`, e só pode usar namespaces aprovados pela foundation. As aplicações não recebem roles de provisionamento.
7. **Aplicações aderem pela convenção GitOps.** Cada aplicação mantém seu `deploy/config.yaml` e segue o [guia GitOps](../gitops/README.md). A sincronização continua manual.

## Inventário

O contrato está em [kubernetes/inventory.schema.json](../kubernetes/inventory.schema.json). O bootstrap valida o documento apenas com a biblioteca padrão do Python e recusa campos desconhecidos.

```json
{
  "schemaVersion": 1,
  "infrastructure": {
    "accountId": "123456789012",
    "region": "us-east-1",
    "namePrefix": "framoryx-hml",
    "source": {
      "repository": "Framoryx/framoryx-infra-foundation",
      "commit": "<sha de 40 caracteres>"
    }
  },
  "platform": {
    "repository": "Framoryx/framoryx-platform",
    "commit": "<sha de 40 caracteres>"
  },
  "clusters": {
    "hml-1": {
      "name": "framoryx-hml-hml-1",
      "endpoint": "https://<id>.gr7.us-east-1.eks.amazonaws.com",
      "certificate_authority_data": "<PEM em base64>",
      "node_security_group_id": "sg-0123456789abcdef0"
    }
  },
  "namespaces": {
    "hml-1": ["framoryx-hml"]
  },
  "grafana": {
    "otlp_url": "https://otlp-gateway-prod-us-east-0.grafana.net/otlp",
    "instance_id": "123456",
    "stack_url": "https://nome.grafana.net",
    "datasource_uids": {"metrics": "uid", "logs": "uid", "traces": "uid"}
  }
}
```

Regras principais:

- `schemaVersion` deve ser o inteiro `1`.
- Os repositórios de origem são fixos: `Framoryx/framoryx-infra-foundation` e `Framoryx/framoryx-platform`. O chart do ApplicationSet é lido de `platform.repository`; o inventário não aceita outro repositório.
- `clusters` e `namespaces` devem ter exatamente os mesmos aliases. Cada lista de namespaces é obrigatória, sem duplicatas e sem `default`, `kube-system`, `kube-public`, `kube-node-lease`, `argocd` ou `observability`.
- O nome EKS deve ser `namePrefix-alias`. O endpoint deve ser HTTPS no domínio EKS da região, sem caminho ou credenciais, e a autoridade certificadora deve conter um certificado PEM.
- `datasource_uids` é opcional e aceita somente `metrics`, `logs` e `traces`.
- Identidades de workload não fazem parte do inventário. Os namespaces vêm da governança da foundation, não das roles IAM.

O inventário não contém segredos. Os tokens `GRAFANA_CLOUD_TOKEN`, `GRAFANA_CLOUD_API_TOKEN` e `GITHUB_DISCOVERY_TOKEN` chegam ao build como variáveis vindas do Secrets Manager, conforme a foundation. O bootstrap falha antes de qualquer chamada se algum deles estiver ausente.

## Bundle

O bundle contém somente:

- `scripts/bootstrap-kubernetes.py`, `scripts/platform_runtime.py` e `scripts/grafana-cloud.py`;
- `kubernetes/inventory.schema.json`, `kubernetes/charts.json` e `kubernetes/argocd/values.yaml`;
- `observability/charts.json`, `observability/values.yaml` e `observability/dashboards/framoryx-hml.json`;
- `inventory.json` na raiz, com permissão `0600`.

Não entram `.git`, Terraform, testes, caches, arquivos locais, credenciais ou links simbólicos. O arquivo é reprodutível: mesmas entradas geram o mesmo SHA-256. O script recusa gravar o bundle dentro do checkout. A transferência continua exigindo VersionId e checksum; não há publicação adicional em GitHub Releases.

## Credenciais da organização

- `GITHUB_DISCOVERY_TOKEN`: leitura persistente para o Argo CD descobrir repositórios e ler Git privado. É entregue pela foundation ao bootstrap.
- `INFRA_REPOSITORY_TOKEN`: token da organização, somente leitura, que o usuário cadastrará para leitura cruzada entre os repositórios de infraestrutura privados. A CI do Platform não precisa dele: o Platform é público e sua CI não faz checkout dos repositórios de infraestrutura.

Conceda cada token somente aos repositórios que precisam dele. Não coloque credenciais nos values, no inventário, em argumentos de comandos ou em logs.

## Bootstrap privado e prova de observabilidade

O API server EKS permanece privado. O CodeBuild temporário usa subnets privadas e saída HTTPS para AWS, GitHub, Helm e Grafana Cloud. Não há runner permanente, bastion ou túnel público.

O build instala ferramentas e charts fixados por checksum, metrics-server, Argo CD, CRDs e controlador de observabilidade e o collector. Argo é ClusterIP, sem admin padrão, Dex ou acesso anônimo. A instalação aguarda os componentes, envia métrica, log JSON e trace OTLP pelo collector interno e consulta Prometheus, Loki e Tempo da stack. Sem os três sinais, o bootstrap falha. Consulte o [contrato de observabilidade](../observability/README.md).

Em cancelamento ou timeout, o orquestrador da foundation interrompe somente o build iniciado por aquela execução. Os forwards locais e arquivos temporários do bootstrap são encerrados.

## Pendências das aplicações

Instalar a plataforma não habilita o produto. Antes de sincronizar workloads, ainda é necessário publicar imagens no ECR com digests reais, configurar profiles remotos/S3, usuários de banco/broker, segredos, certificados mTLS, probes e capacidade. Os serviços AWS e identidades de cada aplicação são solicitados ao `framoryx-infra-services`.

Gateway/controlador, DNS, exposição pública, API Gateway, WAF, KEDA/VPA, alertas e bibliotecas compartilhadas continuam fora desta entrega.

## Referências

- [Decisão de separação dos repositórios](adrs/0002-separacao-repositorios-infra.md)
- [Decisão anterior sobre bootstrap privado](adrs/0001-bootstrap-remoto.md)
- [CodeBuild com VPC](https://docs.aws.amazon.com/codebuild/latest/userguide/vpc-support.html)
