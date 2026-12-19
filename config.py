"""Configuração central, lida do arquivo .env.

`BASE_DIR` é a pasta de DADOS do usuário (.env, ofertas.db, ofertas.session, bot.log).
Empacotado com PyInstaller, é a pasta do .exe (nunca a pasta temporária _MEIPASS); se
essa pasta não permitir gravação (ex.: C:/Program Files), usa
%LOCALAPPDATA%/MonitorDeOfertas.

A GUI edita as chaves de `EDITABLE_KEYS` com `update()`, que grava no .env (preservando
comentários e a ordem das linhas) e atualiza os atributos deste módulo na hora.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import threading
from pathlib import Path

from dotenv import load_dotenv

APP_DIR_NAME = "MonitorDeOfertas"


def is_writable_dir(path: Path) -> bool:
    """True se dá para criar (e apagar) um arquivo em `path`."""
    try:
        fd, tmp = tempfile.mkstemp(prefix=".write_test_", dir=str(path))
    except OSError:
        return False
    try:
        os.close(fd)
        os.remove(tmp)
    except OSError:
        pass
    return True


def fallback_data_dir() -> Path:
    """%LOCALAPPDATA%/MonitorDeOfertas (ou ~/AppData/Local/... se a variável faltar)."""
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(root) / APP_DIR_NAME


def resolve_base_dir(frozen: bool, exe_path: str, source_file: str) -> Path:
    """Pasta de dados: a do .exe (empacotado) ou a do código-fonte. Se o .exe estiver numa
    pasta sem permissão de escrita, usa fallback_data_dir() (criada se preciso)."""
    if not frozen:
        return Path(source_file).resolve().parent
    exe_dir = Path(exe_path).resolve().parent
    if is_writable_dir(exe_dir):
        return exe_dir
    fallback = fallback_data_dir()
    try:
        fallback.mkdir(parents=True, exist_ok=True)
    except OSError:
        return exe_dir  # sem alternativa: segue com a pasta do .exe
    return fallback


def load_env(path: Path) -> None:
    """Carrega o .env SEM interpolação de ${VAR} (um token/senha com "${" não é alterado)."""
    load_dotenv(path, interpolate=False)


BASE_DIR = resolve_base_dir(bool(getattr(sys, "frozen", False)), sys.executable, __file__)
ENV_PATH = BASE_DIR / ".env"
load_env(ENV_PATH)


def _get(name: str, default: str | None = None, required: bool = False) -> str | None:
    value = os.getenv(name, default)
    if required and not value:
        raise RuntimeError(f"Variável de ambiente obrigatória ausente: {name} (veja .env.example)")
    return value


def _to_int(value: str | None, default: int) -> int:
    try:
        return int((value or "").strip() or default)
    except ValueError:
        return default


# Telegram (https://my.telegram.org -> API development tools)
TELEGRAM_API_ID = _to_int(_get("TELEGRAM_API_ID", "0"), 0)
TELEGRAM_API_HASH = _get("TELEGRAM_API_HASH", "")
TELEGRAM_SESSION = _get("TELEGRAM_SESSION", str(BASE_DIR / "ofertas"))

# Quantos dias de histórico ler dos grupos na primeira execução
BACKFILL_DAYS = _to_int(_get("BACKFILL_DAYS", "30"), 30)

# Banco de dados
DB_PATH = _get("DB_PATH", str(BASE_DIR / "ofertas.db"))

# WhatsApp
WHATSAPP_PHONE = _get("WHATSAPP_PHONE", "")  # ex.: +55XXXXXXXXXXX (defina no .env)
WHATSAPP_BACKEND = _get("WHATSAPP_BACKEND", "callmebot")  # (legado) callmebot | twilio

# Notificações de alerta: telegram (padrão) | callmebot | twilio
NOTIFY_BACKEND = (_get("NOTIFY_BACKEND", "") or "telegram").strip().lower()
# Bot criado no @BotFather que vai te mandar os alertas (com notificação no celular)
TELEGRAM_BOT_TOKEN = _get("TELEGRAM_BOT_TOKEN", "")
# Opcional: chat que recebe os alertas. Vazio = você mesmo (detectado automaticamente)
TELEGRAM_NOTIFY_CHAT_ID = _get("TELEGRAM_NOTIFY_CHAT_ID", "")
CALLMEBOT_APIKEY = _get("CALLMEBOT_APIKEY", "")
TWILIO_ACCOUNT_SID = _get("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = _get("TWILIO_AUTH_TOKEN", "")
TWILIO_WHATSAPP_FROM = _get("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886")


# ------------------------------------------------------------------ edição (GUI)
EDITABLE_KEYS: list[str] = [
    "TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_BOT_TOKEN", "TELEGRAM_NOTIFY_CHAT_ID",
    "NOTIFY_BACKEND", "BACKFILL_DAYS", "WHATSAPP_PHONE", "CALLMEBOT_APIKEY",
    "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM",
]
_INT_KEYS = {"TELEGRAM_API_ID": 0, "BACKFILL_DAYS": 30}
_update_lock = threading.Lock()


def current_values() -> dict[str, str]:
    """Valores atuais (como texto) das chaves editáveis."""
    out: dict[str, str] = {}
    for key in EDITABLE_KEYS:
        value = globals().get(key)
        if key == "TELEGRAM_API_ID":
            out[key] = str(value) if value else ""
        else:
            out[key] = "" if value is None else str(value)
    return out


def is_telegram_configured() -> bool:
    return bool(TELEGRAM_API_ID) and bool((TELEGRAM_API_HASH or "").strip())


def _parse(key: str, raw: str):
    """Converte o texto para o tipo do atributo. Lança ValueError se inválido."""
    if key in _INT_KEYS:
        if not raw:
            return _INT_KEYS[key]
        try:
            value = int(raw)
        except ValueError:
            raise ValueError(f"{key} precisa ser um número inteiro (recebido: {raw!r}).") from None
        if value < 0 or (key == "BACKFILL_DAYS" and value == 0):
            raise ValueError(f"{key} precisa ser um número positivo.")
        return value
    if key == "NOTIFY_BACKEND":
        return raw.lower() or "telegram"
    return raw


def _quote(value: str) -> str:
    """Formata o valor para o .env (aspas só quando necessário)."""
    if value == "" or re.fullmatch(r"[A-Za-z0-9_.,:+\-/@=%]*", value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


_LINE_RE = re.compile(r"^(\s*)(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def _write_env(values: dict[str, str]) -> None:
    text = ""
    if ENV_PATH.exists():
        text = ENV_PATH.read_bytes().decode("utf-8-sig")
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    done: set[str] = set()
    for i, line in enumerate(lines):
        m = _LINE_RE.match(line)
        if not m or m.group(2) not in values:
            continue
        key = m.group(2)
        ending = line[len(line.rstrip("\r\n")):] or ""
        lines[i] = f"{m.group(1)}{key}={_quote(values[key])}{ending}"
        done.add(key)
    missing = [k for k in values if k not in done]
    if missing:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
        lines += [f"{k}={_quote(values[k])}{newline}" for k in missing]
    ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = ENV_PATH.with_name(ENV_PATH.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write("".join(lines))
    os.replace(tmp, ENV_PATH)


def update(values: dict[str, str]) -> None:
    """Grava as chaves no .env (cria se não existir) e atualiza os atributos do módulo.

    Lança ValueError (sem gravar nada) se houver chave não editável, valor com quebra
    de linha ou número inválido.
    """
    clean: dict[str, str] = {}
    parsed: dict[str, object] = {}
    for key, raw in values.items():
        if key not in EDITABLE_KEYS:
            raise ValueError(f"Chave não editável: {key}")
        raw = "" if raw is None else str(raw)
        if "\n" in raw or "\r" in raw or "\x00" in raw:
            raise ValueError(f"{key}: o valor não pode conter quebras de linha.")
        raw = raw.strip()
        parsed[key] = _parse(key, raw)
        clean[key] = raw
    if not clean:
        return
    with _update_lock:
        _write_env(clean)
        g = globals()
        for key, raw in clean.items():
            os.environ[key] = raw
            g[key] = parsed[key]
