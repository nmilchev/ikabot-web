# Operação do serviço

O Hub executa as migrações antes de iniciar o servidor. O processo `service_cycle --loop` inicia com o Gunicorn pelo entrypoint da imagem do Hub. Ele verifica a fila de e-mail, os pedidos de exclusão, a manutenção e os monitores. O cache coordena ciclos simultâneos. O prazo de exclusão e os limites de acesso ficam em **Configurações → Cadastro, acesso e operação**.

Se a instalação usar um agendador próprio, defina `SERVICE_CYCLE=false` e execute `python manage.py service_cycle` a cada minuto. Sem esse processo, pedidos de exclusão e e-mails da fila ficam pendentes. O indicador do processo expira depois de cinco minutos.

## Conferência antes de liberar aos clientes

- Preserve `APP_SECRET` e `DJANGO_SECRET_KEY` entre implantações. O primeiro protege as chaves TOTP. O segundo participa da identificação de testes anteriores e dos códigos de recuperação.
- Configure o proxy reverso para substituir os cabeçalhos de endereço do cliente. O Hub usa o endereço visto por `client_ip` para contar cadastros e tentativas de login.
- Confirme `HUB_PUBLIC_URL`, `SITE_URL` e os valores de SMTP. O teste em Configurações envia ao endereço confirmado do administrador. Confira o recebimento e os resultados SPF e DKIM na mensagem. Os registros DNS específicos vêm do provedor.
- No webhook Asaas existente, confira o recebimento de PAYMENT_CONFIRMED, PAYMENT_RECEIVED, PAYMENT_OVERDUE, PAYMENT_CREDIT_CARD_CAPTURE_REFUSED e PAYMENT_REPROVED_BY_RISK_ANALYSIS. A lista atualizada se aplica a novos webhooks. O comprovante enviado é uma confirmação de pagamento do Hub.
- O teste gratuito usa e-mail e identificador de cliente Asaas. A identidade de cobrança só é conhecida quando vinculada. Um e-mail já usado permite novo cadastro sem reiniciar a cortesia. O controle não cruza CPFs nem cartões.

## Monitoramento externo

No Uptime Kuma, use monitores HTTP com intervalo de um minuto, resposta esperada 200 e alertas de falha e recuperação no chat operacional. Monitore a partir de fora do processo do Hub para detectar também a queda do próprio serviço.

| Alvo | Endereço |
| --- | --- |
| Site | URL pública do site |
| Painel | `/health/panel/` na URL do Hub, incluindo banco e cache |
| Agentes da plataforma | `/health/agents/` na URL do Hub |
| Rotina do Hub | `/health/worker/` na URL do Hub |
| Gateway | `http://gateway:8001/__ikabot/health` dentro da rede Docker, ou a rota de saúde no domínio do gateway acessível ao Kuma |

O monitor interno usa o bot da plataforma e o chat global habilitado. `SERVICE_TELEGRAM_CHAT_ID` direciona os alertas para um chat de operação específico. `SERVICE_GATEWAY_HEALTH_URL` substitui o endereço interno do gateway. Confira o destino antes de habilitar. Os agentes de clientes instalados em infraestrutura própria ficam fora desse alerta. O monitor de agentes usa o último heartbeat e ignora nós desativados.

## Backups locais

Manutenção → Backups e agenda mantém a quantidade de cópias recentes configurada. Semanas anteriores começa em zero. Cada semana adicional preserva o último arquivo daquela semana entre as semanas disponíveis. Aumentar esses números exige espaço.

O perfil opcional `restore-check` do Compose inicia o ensaio mensal. Mantenha `hub_v2/ops/restore-check.sh` disponível junto ao Compose e inclua o perfil em `COMPOSE_PROFILES` na instalação que vai executar o ensaio. Confira espaço antes de ativar. O contêiner roda sem rede, monta os backups somente para leitura, importa a cópia mais recente em MariaDB temporário e consulta tabelas de usuários, organizações, jobs e migrações. Grava o resultado no volume `restore_report`, visível em Manutenção. A estimativa de espaço reserva oito vezes o arquivo comprimido mais 5 GiB e pode ser insuficiente para bancos de alta compressão. Não há cópia externa.

## Dados e acesso

- Minha conta → Segurança permite configurar TOTP por chave manual. Guarde os oito códigos de recuperação na ativação. Cada um vale uma vez.
- Minha conta → Privacidade permite baixar ZIP ou pedir exclusão. O prazo inicial é de 14 dias e alterações posteriores não mudam pedidos já feitos. O usuário pode cancelar enquanto o pedido está pendente.
- A rotina revalida a responsabilidade pela organização antes da exclusão. Contas administrativas, donos sem sucessor ativo e responsáveis por registros protegidos de manutenção devem resolver as pendências antes da exclusão.
- Minha organização → Visão geral disponibiliza a exportação para responsáveis autorizados. O ZIP é gerado no pedido e não tem link público. Inclui os campos selecionados dos cadastros e do histórico. Segredos, parâmetros de execução e resultados brutos ficam de fora.
- A exclusão afeta o usuário do Hub. Dados da organização, eventos de auditoria, cópias já realizadas e identificadores de testes anteriores têm ciclos separados.

