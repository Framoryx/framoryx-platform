# Observabilidade de HML no Grafana Cloud

A plataforma instala o chart oficial `k8s-monitoring`, fixado por versão e SHA-256 em [charts.json](charts.json). O bootstrap obtém e confere o arquivo antes do Helm. [values.yaml](values.yaml) contém apenas configuração e os marcadores não secretos de cluster e endpoint; o token não integra os values, o estado Terraform ou os artefatos do build.

## Fluxo e recursos

O Alloy recebe OTLP HTTP no serviço ClusterIP `http://framoryx-otlp.observability.svc.cluster.local:4318` e encaminha métricas, logs e traces ao endpoint HTTPS da stack. Somente a porta OTLP 4318 fica exposta; não há Ingress, LoadBalancer ou receiver OTLP gRPC. A comunicação mTLS das aplicações é uma fronteira independente do transporte de telemetria.

O chart instala Alloy Operator, um collector singleton com armazenamento temporário limitado, kube-state-metrics e Node Exporter. O collector roda sem root, sem capabilities, com imagem somente leitura e `/tmp` em `emptyDir`; não monta paths do host. Logs de pods são lidos pela API Kubernetes. O Node Exporter usa os mounts e permissões do chart oficial para métricas de host. Eventos e métricas do cluster também são coletados. Custos, profiles, instrumentação eBPF e SDK injection não são habilitados.

O Operator e o recurso `Alloy` têm ciclos de prontidão próprios; sucesso do Helm sem um collector pronto não demonstra ingestão. O bootstrap precisa aguardar os componentes antes de enviar o canário. Requests/limits explícitos são valores iniciais de HML e devem ser medidos com o volume real de telemetria.

## Configuração da organização

| Nome | Tipo | Conteúdo |
|---|---|---|
| `GRAFANA_CLOUD_OTLP_URL` | Variável | Endpoint base HTTPS fornecido no cartão OpenTelemetry da stack, normalmente terminado em `/otlp` |
| `GRAFANA_CLOUD_OTLP_INSTANCE_ID` | Variável | Instance ID fornecido nesse mesmo cartão; não presumir que seja igual aos IDs de outros produtos Cloud |
| `GRAFANA_CLOUD_TOKEN` | Segredo | Access policy token de ingestão com `metrics:write`, `logs:write` e `traces:write` |
| `GRAFANA_CLOUD_STACK_URL` | Variável | Origem HTTPS da instância Grafana, como `https://nome.grafana.net`, sem caminho, parâmetros ou credenciais |
| `GRAFANA_CLOUD_API_TOKEN` | Segredo | Token de service account da stack com permissões de publicação de dashboards e leitura/consulta das fontes usadas, por exemplo papel Editor |
| `GRAFANA_CLOUD_METRICS_DATASOURCE_UID` | Variável opcional | UID da fonte Prometheus, obrigatório quando a seleção automática for ambígua |
| `GRAFANA_CLOUD_LOGS_DATASOURCE_UID` | Variável opcional | UID da fonte Loki, obrigatório quando a seleção automática for ambígua |
| `GRAFANA_CLOUD_TRACES_DATASOURCE_UID` | Variável opcional | UID da fonte Tempo, obrigatório quando a seleção automática for ambígua |

O token da API Grafana e o token de ingestão têm responsabilidades distintas. O bootstrap entrega as credenciais de ingestão ao Secret Kubernetes `grafana-cloud`, keys `instance-id` e `token`, acessadas por `SecretKeyRef` no collector. O nome do ID no ambiente do collector é `GRAFANA_CLOUD_INSTANCE_ID`; ele recebe o valor da variável de organização `GRAFANA_CLOUD_OTLP_INSTANCE_ID` por esse Secret. Nunca copiar tokens para ConfigMap ou argumentos de comandos.

## Dashboard e validação real

O [dashboard versionado](dashboards/framoryx-hml.json) reúne CPU, memória e pods, um inventário das métricas `framoryx_app_*`, logs JSON e pesquisa TraceQL. Suas fontes são variáveis; a publicação seleciona os UIDs existentes da stack. Não cria ou altera data sources. O painel de métricas de aplicações pode ficar vazio antes de uma execução instrumentada; valores sintéticos do canário não representam jobs de negócio.

Com credenciais já entregues ao ambiente de execução:

```sh
python3 scripts/grafana-cloud.py publish
python3 scripts/grafana-cloud.py verify --cluster framoryx-hml-hml-1 --trace-id IDENTIFICADOR_HEXADECIMAL --run-id IDENTIFICADOR_DA_VALIDACAO
```

A publicação usa o UID estável `framoryx-hml` e sobrescrita controlada. A verificação consulta as fontes Prometheus/Loki/Tempo pela API autenticada da stack, com prazo de 120 segundos por padrão e requisições limitadas a dez segundos. Redirects são rejeitados; tokens, corpos de resposta e payloads de erro não são escritos nos logs. Respostas HTTP 200 sem evidência não aprovam a prova.

O bootstrap envia três sinais para o mesmo cluster:

- Métrica OTLP `framoryx.app.platform.canary`, soma monotônica positiva com atributo de datapoint `cluster`; consulta Prometheus `framoryx_app_platform_canary_total`. O run ID não vira dimensão de métrica.
- Log JSON com `runId` e `traceId`; a consulta exige o run ID e confere o trace ID da linha. O chart carimba `k8s.cluster.name`, indexado no Loki como `k8s_cluster_name`.
- Span com o trace ID esperado e atributo `run.id`; a consulta usa o trace ID exato no Tempo e confere o identificador da validação.

Os recursos do canário usam `service.name=framoryx-platform-validation`; não devem ser confundidos com aplicações. Somente uma execução da verificação contra a stack, com os três sinais reconhecidos, comprova a conexão. Testes com mocks e render Helm não substituem essa execução.

O dashboard próprio não requer ativação do app Kubernetes Monitoring Cloud. Os dashboards e alertas prontos desse app exigem ativação e instalação de recording/alert rules na stack; instalar Helm sozinho não realiza essa operação. A correlação de logs JSON por `traceId` é pesquisável nos dados, mas o vínculo clicável padrão do datasource Loki exige configuração própria na stack.

## Validação sem cloud

Os testes de [observabilidade](../tests/test_observability.py) verificam HTTPS, ausência de redirects, autenticação, limites, sanitização de erros, publicação idempotente, evidência dos três sinais e invariantes dos values. Para incluir o render do chart oficial, defina `FRAMORYX_TEST_MONITORING_CHART` com o tar fixado e `FRAMORYX_REQUIRE_MONITORING_CHART=1`; o checksum é verificado antes do Helm. Sem o artefato, a renderização é omitida somente quando não for obrigatória.

Referências: [chart e configuração manual](https://grafana.com/docs/grafana-cloud/observe-and-act/monitor-infrastructure/kubernetes-monitoring/configuration/helm-chart-config/hc-manual-config/), [receivers](https://grafana.com/docs/grafana-cloud/observe-and-act/monitor-infrastructure/kubernetes-monitoring/configuration/helm-chart-config/helm-chart/collector-reference/) e [endpoint OTLP Cloud](https://grafana.com/docs/grafana-cloud/send-data/otlp/send-data-otlp/).
