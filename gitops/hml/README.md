# GitOps de HML

Este diretório não contém manifestos aplicáveis. O AppProject `framoryx-hml` e o ApplicationSet de cada cluster são gerados pelo bootstrap a partir do inventário entregue pela foundation, com o alias do cluster, os namespaces aprovados, as versões suportadas do chart e o filtro de workloads habilitados.

Manter uma cópia estática criaria uma segunda definição divergente. Para inspecionar o resultado, consulte os objetos no cluster ou as funções `project_manifest` e `applicationset_manifest` em [scripts/bootstrap-kubernetes.py](../../scripts/bootstrap-kubernetes.py), cobertas pelos testes.

Consulte o [guia GitOps](../README.md) para descoberta, leitura de Git privado, adesão, sincronização e remoção.
