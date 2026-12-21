# Arquitetura

O código fica no pacote `monitor/`. O núcleo (coleta, parser, banco e alertas) não importa nada da interface, então o modo console funciona sem ela.

## Caminho de uma mensagem

1. `main.py` recebe a mensagem do grupo pelo Telethon, ao vivo ou na leitura do histórico.
2. `parser.py` devolve zero ou mais ofertas (título, preço e link).
3. `db.py` grava a mensagem e as ofertas. Uma restrição `UNIQUE` descarta duplicadas.
4. Nas mensagens ao vivo, `alerts.py` compara cada oferta nova com os alertas ativos, e `notifier.py` envia o aviso.

## Threads

A interface e o Telegram rodam em threads separadas:

- A thread principal é do Tk.
- `service.BotService` cria uma thread com o próprio event loop asyncio e roda ali o cliente do Telegram.
- Os callbacks do serviço (`on_state`, `on_log`, `on_new_offers`) são chamados fora da thread do Tk. `gui/dispatcher.py` os coloca numa fila, que a janela esvazia periodicamente.
- No login é o contrário: o serviço precisa esperar o usuário digitar. `gui/login_bridge.py` abre o diálogo na thread do Tk e bloqueia só quem pediu. Uma resposta `None` significa que o usuário cancelou.
- O SQLite usa uma conexão única, protegida por lock.

## Estados do serviço

| Estado | Significado |
|---|---|
| `parado` | Sem conexão |
| `conectando` | Abrindo a conexão, ou esperando para reconectar |
| `aguardando_login` | Esperando telefone, código ou senha |
| `conectado` | Recebendo mensagens |
| `sincronizando` | Lendo o histórico dos grupos |
| `erro` | Falha que precisa de ação do usuário |

Se a rede cair, o serviço volta para `conectando` e tenta de novo com espera exponencial, de 5 a 120 segundos, usando a mesma sessão.

## Busca e migrações

A busca exige todas as palavras digitadas no campo `search_norm`: o título mais as linhas da mensagem que descrevem o produto, sem acentos e em minúsculas. Assim, uma busca por "s25" encontra a oferta mesmo quando o modelo não está no título.

O banco guarda o texto original das mensagens. Ao mudar as regras do parser, aumente `PARSER_VERSION`: na próxima abertura, os títulos salvos são reprocessados numa única transação.

## Pasta de dados

`.env`, `ofertas.db`, `ofertas.session` e `bot.log` ficam na raiz do projeto ou, no aplicativo empacotado, na pasta do `.exe`. Se ela não permitir gravação, o app usa `%LOCALAPPDATA%\MonitorDeOfertas`.
