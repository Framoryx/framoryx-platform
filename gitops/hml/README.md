# Referências estáticas de HML

`project.yaml`, `applicationset.yaml` e `kustomization.yaml` preservam os exemplos estáticos usados para validar o contrato GitOps. Eles representam apenas o destino `hml-1`/`framoryx-hml` e não incorporam todos os filtros e controles do bootstrap atual.

O caminho oficial é o [workflow de HML](../../docs/delivery.md), que gera esses recursos a partir do inventário aplicado, por cluster, com namespaces autorizados e seleção de versão/cluster/workload habilitado. Não aplique estes exemplos sobre o AppProject/ApplicationSet criado pelo bootstrap; isso removeria parte da configuração gerada.

Consulte o [guia GitOps](../README.md) para descoberta, leitura de Git privado, adesão, sincronização e remoção. Estes arquivos não instalam Argo CD, não entregam segredos e não comprovam integração real.
