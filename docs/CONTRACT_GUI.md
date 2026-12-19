# Contrato: núcleo (backend) ↔ interface gráfica (app.py)

Projeto (Python 3.12). Textos para o usuário em pt-BR.
A interface gráfica (`app.py`, pasta `gui/`) só usa as APIs abaixo. O backend não importa nada da GUI.

## 1. config.py — caminhos e configurações editáveis
- `config.BASE_DIR: Path` — pasta de DADOS do usuário. Quando empacotado com PyInstaller
  (`getattr(sys, "frozen", False)`), é a pasta do `.exe` (`Path(sys.executable).parent`), NUNCA `_MEIPASS`.
  `.env`, `ofertas.db`, `ofertas.session` e `bot.log` ficam em `BASE_DIR`.
  Se a pasta do `.exe` não permitir gravação (testado criando/apagando um arquivo temporário),
  `BASE_DIR` passa a ser `%LOCALAPPDATA%\MonitorDeOfertas` (criada se preciso).
- `config.ENV_PATH: Path` — `BASE_DIR / ".env"` (lido sem interpolação de `${VAR}`).
- `config.EDITABLE_KEYS: list[str]` — chaves que a GUI pode editar:
  `TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_BOT_TOKEN, TELEGRAM_NOTIFY_CHAT_ID, NOTIFY_BACKEND,
   BACKFILL_DAYS, WHATSAPP_PHONE, CALLMEBOT_APIKEY, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WHATSAPP_FROM`
- `config.current_values() -> dict[str, str]` — valores atuais (strings) das EDITABLE_KEYS.
- `config.update(values: dict[str, str]) -> None` — grava no `.env` (preservando comentários/linhas
  existentes; acrescenta chaves que faltam) E atualiza os atributos do módulo `config` na hora
  (com os mesmos tipos de hoje, ex.: TELEGRAM_API_ID int). Se o `.env` não existir, cria.
- `config.is_telegram_configured() -> bool` — API_ID e API_HASH preenchidos.

## 2. history.py — dados estruturados para a tela de busca
```python
@dataclass
class WindowSummary:
    label: str                 # "Últimas 24h" | "Últimos 7 dias" | "Últimos 30 dias"
    days: float                # 1, 7, 30
    count: int
    min_price: float | None
    avg_price: float | None
    max_price: float | None
    last_price: float | None
    min_offer: db.Offer | None   # oferta mais barata da janela
    last_offer: db.Offer | None  # oferta mais recente da janela

@dataclass
class HistoryData:
    query: str
    windows: list[WindowSummary]   # sempre 3, na ordem 24h, 7d, 30d
    offers: list[db.Offer]         # TODAS as ofertas dos últimos 30 dias, ordem cronológica CRESCENTE
    cheapest: list[db.Offer]       # até 10 mais baratas dos 30 dias (preço crescente)

def get_history_data(query: str, now: datetime | None = None) -> HistoryData
def fmt_dt(dt: datetime) -> str          # já existe: "dd/mm HH:MM" em America/Sao_Paulo
```
`price_history(query)` (texto para o Telegram) continua existindo e passa a usar `get_history_data`.
Funções síncronas e rápidas; podem ser chamadas da thread da GUI (db tem lock).

## 3. db.py — extras para a GUI
- `db.stats() -> dict` com `{"total_offers": int, "groups": int, "last_offer_at": datetime | None}`
- `db.suggest_titles(prefix: str, limit: int = 8) -> list[str]` — títulos distintos (por
  `title_norm`), mais recentes primeiro, cujo texto de busca (`search_norm` = título + bloco do
  produto da mensagem) contém TODAS as palavras digitadas (substring). Para autocompletar; a GUI
  pode pedir `limit=50` (máximo aceito: `db.SUGGEST_MAX` = 200; rápido em ~10k ofertas).
  Retorna [] se prefix < 2 chars.
- Busca (`history.get_history_data` → `db.search_offers(terms, since)`): todas as palavras (AND,
  substring) no `search_norm` da oferta — não só no título. Assim "s25" acha uma oferta cujo
  título é o nome do produto mesmo que o grupo use uma linha de "gancho" no topo da mensagem.
- Diagnóstico (não usado pela GUI hoje): `db.insert_message(...)`, `db.unparsed_samples(chat_id=None,
  limit=20, price_hint_only=False) -> list[db.StoredMessage]` (mensagens guardadas sem oferta
  reconhecida) e `db.message_stats() -> list[dict]` (por grupo: messages, with_offers, without_offers).
- Migração automática ao abrir o banco (`db.get_conn`): meta `schema_version` e `parser_version`;
  ao mudar `parser.PARSER_VERSION`, os títulos das ofertas guardadas são reprocessados (uma vez,
  numa transação; a primeira abertura após atualizar pode levar alguns segundos).
- `db.insert_manual_offer(title: str, price: float, link: str | None = None, chat_title: str = "Manual", posted_at: datetime | None = None, raw_text: str | None = None) -> int` — registra uma observação manual de preço (`chat_id=0`, `message_id` negativo sequencial para não colidir) e retorna o `id` da oferta. Lança `ValueError` se `title` vazio ou `price <= 0` / inválido.
- `db.recent_offers(limit: int = 50, since: datetime | None = None) -> list[Offer]` — retorna as ofertas mais recentes (ordem decrescente de `posted_at`, `id`).
- Já existentes: `list_alerts(active_only=True) -> list[Alert]`, `deactivate_alert(id) -> bool`.

### `gui/backend.py` (`RealBackend`)
Além dos wrappers acima, expõe para a GUI:
- `RealBackend.recent_offers(limit: int = 50, days: int | None = None) -> list[db.Offer]`
- `RealBackend.record_price(title: str, price: float, store: str = "Manual", link: str | None = None) -> int` (aceita `float` ou string formatada via `alerts.parse_price`, delega para `db.insert_manual_offer`).

## 4. alerts.py — extras síncronos para a GUI
- `alerts.create_alert(query: str, target_price: float) -> int` — cria e retorna o id
  (normaliza a query igual ao comando /alerta). Lança `ValueError` se query vazia ou preço <= 0.
- `alerts.parse_price(token: str) -> float | None` — já existe (aceita "3.499,90", "R$ 299" etc.).

## 5. service.py — monitor do Telegram rodando em segundo plano
```python
class BotService:
    def __init__(self,
                 on_state: Callable[[str, str], None],      # (estado, detalhe) — ver estados abaixo
                 on_log: Callable[[str], None] | None = None,         # linha de log legível
                 on_new_offers: Callable[[int], None] | None = None,  # n ofertas novas (ao vivo ou backfill)
                 ): ...
    def start(self,
              ask_phone: Callable[[], str | None],
              ask_code: Callable[[], str | None],
              ask_password: Callable[[], str | None]) -> None
        # NÃO bloqueia. Cria uma thread daemon com seu próprio event loop asyncio e roda
        # tudo o que main.run() faz hoje (handlers ao vivo, Mensagens Salvas, backfill, heartbeat,
        # ensure_notify_bot_started). Os ask_* são chamados A PARTIR DA THREAD DO SERVIÇO e
        # devem BLOQUEAR até o usuário responder; retornar None = usuário cancelou → estado "parado".
        # Recusar token de bot no login (mesma regra do main.ask_phone) e sessão de bot.
    def stop(self) -> None            # desconecta e encerra a thread (idempotente, timeout ~10s)
    def close(self) -> None           # remove os handlers de log do serviço (chamar ao encerrar a GUI)
    def send_test_notification(self) -> concurrent.futures.Future[bool]
        # agenda notifier.send_notification no loop do serviço (ou num loop temporário se parado);
        # o future sempre termina (pode ser cancelado se o serviço parar); a GUI usa timeout de 25s
    @property
    def state(self) -> str
    @property
    def account_name(self) -> str | None
```
Estados (`on_state(estado, detalhe)`): `"parado"`, `"conectando"`, `"aguardando_login"`,
`"conectado"` (detalhe = nome da conta), `"sincronizando"` (backfill rodando; detalhe = progresso,
ex.: "grupo 3/25"), `"erro"` (detalhe = mensagem legível). Se a conexão cair por rede, o serviço
volta a `"conectando"` (detalhe = "Reconectando em Ns...") e reconecta sozinho com espera
exponencial (5s → 120s), reaproveitando a sessão.
**Todos os callbacks são chamados da thread do serviço** — a GUI deve repassá-los para a thread
do Tk (ex.: `queue.Queue` + `root.after`). Nenhum callback pode lançar exceção para o serviço
(o serviço envolve as chamadas em try/except).

`main.py` (modo console) continua funcionando como hoje.
