# Monitor de Ofertas

[![CI](https://github.com/Vinissokkj/monitor-de-ofertas/actions/workflows/ci.yml/badge.svg)](https://github.com/Vinissokkj/monitor-de-ofertas/actions/workflows/ci.yml)

Desktop app and Telegram bot that reads the deal groups you already follow, extracts product names and prices from free-text messages, and keeps a searchable price history with alerts.

*[Guia de uso em português](docs/GUIA.pt-BR.md). The interface and the code comments are in Brazilian Portuguese.*

![Price history of a product, with chart and offers](docs/img/grafico.png)

<details>
<summary>More screenshots</summary>

![Offer cards](docs/img/busca-cards.png)
![Price alerts](docs/img/alertas.png)

</details>

*Screenshots use sample data.*

## Features

- **Collects offers** from the Telegram groups and channels in your account, live and from the last 30 days.
- **Extracts title, price and link** from informal messages. The parser ignores old prices ("De R$ 399"), installments ("10x de R$ 349,90"), coupons and shipping, and handles messages with several products.
- **Shows price history** for the last 24 hours, 7 days and 30 days, with a chart and the cheapest offers.
- **Sends price alerts** through a Telegram bot or WhatsApp (CallMeBot or Twilio).
- **Runs two ways:** a Windows app, or a console process controlled by Telegram commands.

## How it works

```mermaid
flowchart LR
    T[Telegram groups] --> M[main.py<br>Telethon client]
    M --> P[parser.py]
    P --> D[(SQLite)]
    D --> H[history.py] --> G[gui/]
    M --> A[alerts.py] --> N[notifier.py]
```

| Module | Responsibility |
|---|---|
| `monitor/main.py` | Telegram client: live messages, history sync and commands. Also the console mode |
| `monitor/parser.py` | Price and title extraction: regular expressions plus a score that picks the most descriptive line |
| `monitor/db.py` | SQLite storage, migrations and text search |
| `monitor/service.py` | Runs the client in a background thread for the desktop app, with login and reconnection |
| `monitor/alerts.py`, `monitor/notifier.py` | Alert matching, deduplication and delivery |
| `monitor/gui/` | CustomTkinter interface |

Threads, service states and migrations are described in [docs/ARQUITETURA.md](docs/ARQUITETURA.md) (in Portuguese).

## Getting started

Requires Windows and Python 3.12.

```powershell
git clone https://github.com/Vinissokkj/monitor-de-ofertas
cd monitor-de-ofertas
pip install -r requirements.txt
copy .env.example .env
```

Get your API ID and hash at https://my.telegram.org and fill in `.env`. Then run one of:

```powershell
python app.py              # desktop app
python -m monitor.main     # console mode
```

To build a standalone `.exe`, install `requirements-build.txt` and run `.\build.ps1`.

## Development

```powershell
pip install -r requirements-dev.txt
ruff check .
python -m pytest
```

The tests cover the parser, storage, migrations, alerts, the login flow and the interface. They use a fake Telegram client, so no account is needed.

## Privacy

The history, settings and Telegram session stay on your computer. Alerts go through the service you choose (Telegram, CallMeBot or Twilio). **Never share the `.session` file:** it gives full access to your Telegram account.

## Next steps

- Measure the parser against a labeled set of real messages.
- Group offers of the same product posted with different titles.
- Support Linux in the desktop app.
