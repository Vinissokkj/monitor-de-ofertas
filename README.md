# Price Monitor (Monitor de Ofertas)

Desktop app and Telegram bot that reads the deal groups you already follow, extracts product names and prices from free-text messages, and keeps a searchable price history with alerts.

*Guia de uso em português: [docs/GUIA.pt-BR.md](docs/GUIA.pt-BR.md). The app interface is in Brazilian Portuguese.*

## What it does

- **Collects offers** from every Telegram group and channel in your account, live and from the last 30 days.
- **Extracts title, price and link** from informal messages. The parser ignores old prices ("De R$ 399"), installments ("10x de R$ 349,90"), coupons and shipping, and handles messages with several products.
- **Shows price history** for the last 24 hours, 7 days and 30 days, with a chart and the cheapest offers.
- **Sends price alerts** through a Telegram bot, or WhatsApp (CallMeBot or Twilio).
- **Runs two ways:** a Windows app with a graphical interface, or a console process controlled by Telegram commands.

## How it works

```
Telegram groups ──> service.py / main.py ──> parser.py ──> db.py (SQLite)
                    (Telethon, asyncio)      (heuristics)      │
                                                               ├──> history.py ──> gui/ (search, chart)
                                                               └──> alerts.py ──> notifier.py
```

| Module | Responsibility |
|---|---|
| `parser.py` | Price and title extraction: regular expressions plus a scoring system that picks the most descriptive line |
| `db.py` | SQLite storage, schema migrations, text search and reprocessing of old titles when the parser changes |
| `service.py` | Runs the asyncio Telegram client in its own thread: login, reconnection and rate-limit waits |
| `alerts.py`, `notifier.py` | Alert matching, deduplication and delivery |
| `gui/` | CustomTkinter interface. It only talks to the core through the contract in [`docs/CONTRACT_GUI.md`](docs/CONTRACT_GUI.md) |

## Running it

Requires Python 3.12 on Windows.

```powershell
pip install -r requirements.txt
copy .env.example .env    # then fill in your Telegram API credentials
python app.py             # desktop app
python main.py            # console mode
```

Get the Telegram credentials at https://my.telegram.org. To build the `.exe`, run `.\build.ps1`.

## Tests

```powershell
python -m pytest tests
```

The suite has more than 300 test cases, covering the parser, storage, migrations, alerts, the login flow and the interface.

## Privacy

Everything stays on your computer. The `.env`, the database, the logs and the Telegram session file are in `.gitignore`. **Never share the `.session` file:** it gives full access to your Telegram account.

## Possible next steps

- Measure the parser against a labeled set of real messages.
- Group offers of the same product posted with different titles.
- Support Linux for the desktop app.
