# Terraform de homologação

## Estrutura

- bootstrap prepara o bucket e a chave KMS do estado remoto.
- environments/hml compõe rede, clusters EKS e serviços de dados.
- modules contém as implementações compartilhadas.

Esta entrega contém código de infraestrutura e testes com provider simulado. Nenhum recurso AWS foi criado e nenhum plano contra uma conta real foi executado.

## Entradas obrigatórias

Informe conta, região, zonas, role ou usuário IAM administrativo, versões EKS/PostgreSQL/RabbitMQ e nomes globais dos buckets. Os valores em terraform.tfvars.example são ilustrativos. Antes de usá-los, consulte a disponibilidade regional, permissões e quotas da conta. A conta deve corresponder à identidade usada pelo provider.

A senha RabbitMQ deve ser fornecida por TF_VAR_mq_password a partir de um mecanismo externo de segredos. Evite digitá-la em argumentos, arquivos versionados ou logs. O provider AWS mantém essa senha no estado, embora Terraform a oculte na saída. A senha PostgreSQL é gerenciada pelo RDS no Secrets Manager.

## Backend e bootstrap

O bootstrap começa com estado local para resolver a criação inicial do backend. Seu estado deve ser armazenado com acesso restrito e incorporado ao procedimento de backup ou migração definido pelo operador. Bucket e chave têm proteção contra destruição, versionamento, bloqueio público e criptografia KMS. Exclusão exige revisão explícita do código de proteção.

O ambiente HML usa backend S3 com lockfile nativo. Copie backend.hcl.example para backend.hcl e configure bucket, conta, região e ARN da chave gerados pelo bootstrap. O executor precisa de permissões no objeto de estado, no lockfile, no bucket e na chave KMS. Não conceda acesso ao estado às aplicações.

## Validação sem AWS

Execute a partir da raiz do repositório:

```sh
terraform fmt -check -recursive terraform
terraform -chdir=terraform/bootstrap init -backend=false
terraform -chdir=terraform/bootstrap validate
terraform -chdir=terraform/bootstrap test
terraform -chdir=terraform/environments/hml init -backend=false
terraform -chdir=terraform/environments/hml validate
terraform -chdir=terraform/environments/hml test
```

Os testes usam mock_provider e command=plan. A CI instala ferramentas por checksum, utiliza o lockfile do provider e executa essa validação sem credenciais AWS.

## Preparação do plano real

Depois de revisar conta, custo e variáveis, configure as credenciais externas da sessão e o backend. Para uma cópia já inicializada sem backend, use reconfigure.

```sh
terraform -chdir=terraform/environments/hml init -reconfigure -backend-config=backend.hcl
terraform -chdir=terraform/environments/hml plan -var-file=terraform.tfvars -out=hml.tfplan
```

O plano contém informações sensíveis e precisa de armazenamento restrito. A CI desta entrega não executa apply, destroy, autenticação AWS ou promoção automática de infraestrutura. A execução de um plano real ainda depende da configuração da conta e da revisão operacional.

## Decisões iniciais de capacidade e disponibilidade

| Item | Proposta inicial HML | Consequência |
| --- | --- | --- |
| Clusters | Mapa com hml-1 | Outras entradas criam novos controles EKS e novos custos |
| Nós de sistema | Um nó t3.medium | Serviços ficam concentrados nesse nó inicialmente |
| Grupo de extração | t3.large, desejado zero, mínimo zero | Exige ajuste explícito antes de receber workloads |
| NAT | Um gateway compartilhado | Falha da AZ do NAT afeta a saída das outras zonas |
| PostgreSQL | db.t4g.micro, Single-AZ | Sem standby de disponibilidade |
| RabbitMQ | mq.t3.micro, SINGLE_INSTANCE | Manutenção ou falha interrompe o broker |
| Volumes dos nós | gp3 criptografado | Disco local continua sujeito à política de recuperação |
| Retenção de logs EKS/PostgreSQL | 14 dias | Ajustar conforme necessidade de operação |

Esses tamanhos são propostas técnicas para estimativa e medição. Créditos, orçamento e disponibilidade não foram verificados. NAT por AZ, RDS Multi-AZ e RabbitMQ com três zonas são opções explícitas que alteram o custo.

Todos os clusters deste root compartilham região, VPC, banco, broker e buckets. Isso prepara múltiplos clusters de HML, sem implementar ambientes isolados, rede entre regiões, mesh ou recuperação entre clusters.

## Operação dos componentes

O endpoint EKS é privado por padrão. Administração e bootstrap Kubernetes exigem conectividade com a VPC. A exposição pública opcional exige CIDRs explícitos. Os acessos administrativos são concedidos aos principals informados; o criador não recebe acesso implícito.

Os grupos EKS usam AL2023 x86_64. Selecione tipos de instância dessa arquitetura. Terraform controla min/max/desired nesta base. Nenhum autoscaler de nós foi instalado. A política CNI está associada ao node role; separar essa identidade é uma evolução do bootstrap.

O EKS usa uma chave KMS por cluster para os secrets; o backend possui uma chave própria. Essas chaves acrescentam custo ao ambiente. Os logs gerais do Amazon MQ são gerenciados pelo serviço e sua retenção ainda precisa de configuração operacional.

Os serviços de dados aceitam conexões dos security groups dos nós dos clusters configurados. O PostgreSQL usa 5432 e RabbitMQ AMQPS 5671. As aplicações precisam de usuários e permissões próprios, configuração TLS adequada e entrega externa de credenciais. O segredo administrativo do RDS não deve ser usado como credencial compartilhada das aplicações. A console do broker não tem regra de entrada nesta base.

A mudança de usuários RabbitMQ exige procedimento próprio, porque o provider não detecta integralmente alterações desses usuários. O snapshot final do PostgreSQL precisa de nome único quando ocorrer uma remoção autorizada. Alterações de versão e classe precisam respeitar as combinações aceitas pela AWS.

Os buckets de arquivos não recebem expiração automática nesta base. A expiração de originais e ZIPs depende do estado dos jobs e da disponibilidade de cada recurso. A limpeza de imagens ECR atinge somente imagens sem tag; preserve tags dos digests implantados e necessários para rollback.

## Integrações posteriores

Ainda faltam identidades AWS por workload, usuários específicos do banco/broker, bootstrap Argo CD, segredos e certificados, Gateway/controlador, API Gateway/WAF, observabilidade operacional e testes ponta a ponta. Os outputs fornecem referências de infraestrutura, sem instalar os workloads do chart.

O chart0.2.0 oferece nodeSelector e tolerations para direcionar o worker ao grupo de extração. A configuração HML do worker usa o label/taint framoryx.io/workload=extraction. O grupo permanece com desired_size zero nesta base; é necessário habilitar capacidade por revisão antes de ativar o workload. Requests/limits de ephemeral-storage e scratch são configurados na aplicação, separadamente do disco EBS dos nós.
