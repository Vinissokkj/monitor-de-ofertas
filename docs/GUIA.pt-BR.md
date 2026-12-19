# Bot de Ofertas (Telegram → histórico de preços + alertas de preço)

## Aplicativo (MonitorDeOfertas.exe)

O jeito mais fácil de usar: **dê dois cliques em `MonitorDeOfertas.exe`**. Não precisa ter Python instalado.

**Primeiro acesso (login no Telegram):** preencha `TELEGRAM_API_ID` e `TELEGRAM_API_HASH` na aba *Configurações* (ou no `.env`) e clique em **Conectar**. O app abre janelinhas pedindo, em ordem:
1. seu **telefone** com DDI, ex.: `+5511999998888`;
2. o **código** que o Telegram te enviou (no app do Telegram, não por SMS);
3. a **senha de verificação em duas etapas (2FA)**, se você tiver uma.

Depois disso o login fica salvo em `ofertas.session` e o app conecta sozinho ao abrir.

**Abas:**
- **Buscar** — digite um produto: menor preço em 24h / 7 / 30 dias, gráfico de preços e a lista das ofertas (duplo clique abre o link).
- **Alertas** — crie e remova alertas de preço ("me avise quando X custar até R$ Y") e envie uma notificação de teste.
- **Configurações** — credenciais do Telegram, bot de alertas e WhatsApp (grava no `.env`).
- **Log** — o que o monitor está fazendo agora (o mesmo conteúdo vai para `bot.log`).

**Importante — mantenha o `.exe` na mesma pasta dos dados.** O app lê e grava `.env`, `ofertas.db`, `ofertas.session` e `bot.log` **na pasta onde o `.exe` está**. Se você mover só o `.exe` para outro lugar, ele começa do zero (sem configurações, sem histórico e pedindo login de novo). Para levar para outra pasta/PC, copie os quatro arquivos juntos. Crie um atalho na Área de Trabalho em vez de mover o `.exe`. Se a pasta do `.exe` não permitir gravação (ex.: `C:\Program Files`), os dados ficam em `%LOCALAPPDATA%\MonitorDeOfertas` (o `bot.log` é rotativo: até 2 MB + 3 cópias antigas).

Só pode haver **um** Monitor aberto por vez (os dois brigariam pelo arquivo de sessão do Telegram); ao abrir de novo aparece o aviso "O Monitor de Ofertas já está aberto.".

**Aviso do Windows SmartScreen:** como o `.exe` não é assinado digitalmente, na primeira vez o Windows pode mostrar "O Windows protegeu o computador". Clique em **Mais informações → Executar assim mesmo**.

**Gerar o `.exe` de novo** (depois de alterar o código):
```powershell
pip install -r requirements-build.txt
.\build.ps1            # roda os testes, gera dist\MonitorDeOfertas.exe e copia para esta pasta
```
(Feche o app antes, senão a cópia final falha. Se o PowerShell bloquear scripts: `powershell -ExecutionPolicy Bypass -File .\build.ps1`.)

**Modo console** (sem interface gráfica) continua disponível: `python main.py` — veja abaixo. Não rode o console e o app ao mesmo tempo.


Conecta na **sua conta** do Telegram, lê todos os grupos/canais em que você está, extrai os preços das ofertas e guarda num banco local (`ofertas.db`).

## Instalação
```powershell
pip install -r requirements.txt
```

## Configuração (`.env`)
1. **Telegram:** entre em https://my.telegram.org → *API development tools*, crie um app e preencha `TELEGRAM_API_ID` e `TELEGRAM_API_HASH`.
2. **Bot de alertas (padrão):** no Telegram, abra o **@BotFather**, envie `/newbot`, escolha um nome e um usuário terminado em `bot`, e cole o token recebido em `TELEGRAM_BOT_TOKEN`. O programa inicia a conversa com o bot sozinho na primeira execução.
3. *(Opcional)* **WhatsApp** em vez do Telegram: `NOTIFY_BACKEND=callmebot` (+ `CALLMEBOT_APIKEY`) ou `NOTIFY_BACKEND=twilio` (+ `TWILIO_*`). Detalhes no `.env.example`.

## Rodar
```powershell
python main.py
```
Na primeira vez ele pede seu telefone e o código de login do Telegram. Depois roda sozinho e carrega em segundo plano os últimos 30 dias dos grupos (`BACKFILL_DAYS`).

## Uso — no chat **Mensagens Salvas** do Telegram
| Você digita | O bot responde |
|---|---|
| `air fryer mondial` | histórico de preços das últimas 24h, 7 dias e 30 dias + as ofertas mais baratas |
| `/preco iphone 15` | o mesmo |
| `/alerta iphone 15 128gb 3500` | cria um alerta: quando aparecer por ≤ R$ 3.500, o seu bot de alertas te manda a oferta (com notificação) |
| `/alertas` | lista os alertas ativos |
| `/remover 3` | remove o alerta 3 |
| `/testealerta` | envia uma notificação de teste |
| `/ajuda` | ajuda |

As respostas do bot começam com 🤖. Os logs ficam em `bot.log`.

> ⚠️ O arquivo `ofertas.session` dá acesso total à sua conta do Telegram — não compartilhe (já está no `.gitignore`).
