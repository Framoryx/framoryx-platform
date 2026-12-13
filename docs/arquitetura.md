# Organização da plataforma

## Responsabilidades

A plataforma fornece infraestrutura compartilhada e templates de implantação. Cada aplicação mantém seu deploy/config.yaml no próprio repositório, com os valores necessários para sobrescrever os padrões.

O chart compartilhado deve oferecer configuração de ConfigMap, exposição, recursos, probes e HPA. O schema dos valores deverá ser validado na CI antes de renderizar os manifests. APIs e workers precisam de opções compatíveis com suas formas de execução.

A plataforma descobre aplicações por uma convenção a definir. O cadastro não depende de uma lista fixa de nomes de serviços neste repositório.

## Fluxo de entrega

A CI da aplicação valida o código, publica a imagem no ECR e propõe a atualização do digest no arquivo da própria aplicação. O Argo CD combina esse arquivo com uma versão fixada do chart compartilhado e sincroniza o ambiente.

A promoção entre ambientes reutiliza o digest aprovado. Precisamos definir branches ou arquivos por ambiente e prevenir ciclos de publicação ao atualizar o digest.

## Definições pendentes

- Schema e valores padrão do chart.
- Descoberta dos repositórios e permissões de implantação.
- Organização dos valores por ambiente.
- Recurso de exposição e controlador utilizado.
- Topologia AWS, orçamento e estado remoto do Terraform.
- Distribuição, rotação e revogação de certificados e segredos.
- Escala e encerramento dos workers.
- Critérios de integração real e smoke tests de homologação.

## Estado

Esta entrega registra a organização aprovada. Chart, Terraform, workflows e bootstrap do Argo CD serão implementados nas próximas etapas.
