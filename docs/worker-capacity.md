# Capacidade do worker em homologação

O dimensionamento precisa considerar CPU, memória, disco temporário, concorrência e duração de execução. O tamanho compactado do vídeo é um indicador parcial; resolução, codec, quantidade de frames, modo de extração e tamanho descompactado também influenciam o consumo.

O Terraform permite selecionar tipos de instância e tamanho de disco por grupo EKS. O chart permite configurar requests/limits e o volume scratch do pod. A alteração de um não ajusta automaticamente o outro.

## Estratégia inicial proposta

1. Medir vídeos representativos nos modos e formatos suportados, com concorrência explicitamente controlada.
2. Ajustar requests/limits e disco scratch com margem baseada nessas medições.
3. Aumentar a capacidade do grupo de extração quando um único job precisar de mais recursos.
4. Acrescentar réplicas para atender mais jobs quando o ciclo de consumo, lease, ACK e recuperação estiver validado.
5. Avaliar VPA em modo de recomendação antes de permitir alterações automáticas.

VPA necessita de instalação e métricas no cluster. Recursos recomendados podem superar a capacidade dos nós existentes. Ajustar CPU/memória automaticamente durante processamento também depende das capacidades de resize/restart da versão Kubernetes e da política do controlador.

Escala por CPU simultânea em HPA e VPA precisa de desenho conjunto, porque as alterações de requests influenciam o cálculo de utilização. Para o worker, a fila e a duração dos jobs são sinais adicionais a avaliar para escala horizontal.

A configuração desta entrega não instala KEDA, VPA, Karpenter ou Cluster Autoscaler. O grupo de extração começa sem nós. O chart0.2.0 permite declarar nodeSelector e tolerations para esse grupo; sua capacidade precisa ser aumentada antes de habilitar o workload. Alterações de tipo de instância, disco e rollout podem substituir nós e interromper execuções.

## Critérios de validação

- Memória máxima, CPU, tempo e disco por extração.
- Quantidade de frames e tamanho do ZIP.
- Tempo de espera na fila e duração de renovação do lease.
- Encerramento e recuperação após substituir pod ou nó.
- Custo estimado por hora e por conjunto de extrações.

O perfil local usa arquivos temporários do pod. Aumentar recursos não muda sua durabilidade. A recuperação coordenada e ACK após desfecho durável já têm prova técnica local no repositório da aplicação. Para HML, ainda faltam integração S3/Amazon MQ e comprovação de recuperação diante de perda real de pod/nó, com capacidade e timeouts compatíveis.

## Referências

- [Autoscaling Kubernetes](https://kubernetes.io/docs/concepts/workloads/autoscaling/)
- [Vertical Pod Autoscaling](https://kubernetes.io/docs/concepts/workloads/autoscaling/vertical-pod-autoscale/)
- [Base Terraform HML](https://github.com/Framoryx/framoryx-infra-foundation)
