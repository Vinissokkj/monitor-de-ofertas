"""Camada de persistência (SQLite). Contrato compartilhado entre os módulos.

Tabelas:
  offers    -> cada preço encontrado numa mensagem de grupo de ofertas
  messages  -> TODAS as mensagens de texto dos grupos (para diagnóstico e para reaplicar
               melhorias do parser no futuro)
  alerts    -> alertas de preço definidos pelo usuário

Migrações (em get_conn, idempotentes): meta 'schema_version' e 'parser_version'.
"""
from __future__ import annotations

import math
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

import config

_lock = threading.Lock()
_init_lock = threading.Lock()  # só para criar a conexão (get_conn é chamada com _lock retido)
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS offers (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id      INTEGER NOT NULL,
    chat_title   TEXT    NOT NULL,
    message_id   INTEGER NOT NULL,
    posted_at    TEXT    NOT NULL,          -- ISO-8601 UTC
    title        TEXT    NOT NULL,          -- descrição/linha do produto
    title_norm   TEXT    NOT NULL,          -- minúsculo, sem acentos (para busca)
    price        REAL    NOT NULL,
    link         TEXT,
    raw_text     TEXT    NOT NULL,
    search_norm  TEXT,                      -- normalize(título + bloco do produto), p/ busca
    UNIQUE(chat_id, message_id, price, title_norm)
);
CREATE INDEX IF NOT EXISTS idx_offers_posted ON offers(posted_at);

CREATE TABLE IF NOT EXISTS messages (
    chat_id       INTEGER NOT NULL,
    message_id    INTEGER NOT NULL,
    chat_title    TEXT    NOT NULL,
    posted_at     TEXT    NOT NULL,         -- ISO-8601 UTC
    text          TEXT    NOT NULL,
    parsed_count  INTEGER NOT NULL DEFAULT 0,  -- ofertas extraídas pelo parser
    PRIMARY KEY (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_messages_posted ON messages(posted_at);

CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    query         TEXT    NOT NULL,         -- termo como o usuário digitou
    query_norm    TEXT    NOT NULL,
    target_price  REAL    NOT NULL,
    created_at    TEXT    NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS alert_hits (
    alert_id  INTEGER NOT NULL,
    offer_id  INTEGER NOT NULL,
    sent_at   TEXT    NOT NULL,
    PRIMARY KEY (alert_id, offer_id)
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


@dataclass
class Offer:
    id: int
    chat_id: int
    chat_title: str
    message_id: int
    posted_at: datetime
    title: str
    price: float
    link: str | None
    raw_text: str


@dataclass
class Alert:
    id: int
    query: str
    query_norm: str
    target_price: float
    created_at: datetime
    active: bool


def get_conn() -> sqlite3.Connection:
    """Conexão única do processo, criada na primeira chamada (thread-safe).

    Double-checked locking com `_init_lock` (separado de `_lock`, que as funções abaixo
    já seguram ao chamar get_conn): `_conn` só é publicada depois dos PRAGMAs e do schema,
    então nenhuma thread usa uma conexão sem tabelas nem abre uma segunda conexão."""
    global _conn
    conn = _conn
    if conn is not None:
        return conn
    with _init_lock:
        if _conn is None:
            new = sqlite3.connect(config.DB_PATH, check_same_thread=False)
            try:
                new.row_factory = sqlite3.Row
                new.execute("PRAGMA journal_mode=WAL")
                new.execute("PRAGMA synchronous=NORMAL")
                new.execute("PRAGMA busy_timeout=5000")
                new.executescript(SCHEMA)
                _migrate(new)
            except BaseException:
                new.close()
                raise
            _conn = new
        return _conn


# ---------------------------------------------------------------- migrações
SCHEMA_VERSION = 2


def build_search_norm(title: str, raw_text: str, multi: bool = False) -> str:
    """Texto normalizado usado na busca: título + bloco do produto da mensagem (as linhas
    antes do preço, sem links/descrições longas). Em mensagens com várias ofertas, só o
    título (o bloco misturaria produtos diferentes)."""
    from text_utils import normalize
    if multi or not raw_text:
        return normalize(title or "")
    import parser as offer_parser
    return normalize(f"{title or ''} {offer_parser.product_block(raw_text)}")


def _meta_get(conn: sqlite3.Connection, key: str) -> str | None:
    r = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return r[0] if r else None


def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def reparse_offers(conn: sqlite3.Connection) -> dict:
    """Reaplica o parser atual ao raw_text de cada oferta guardada (sem commit; o chamador
    controla a transação). Atualiza title/title_norm quando a mensagem, reprocessada, tem
    exatamente uma oferta com o mesmo preço da linha; recalcula search_norm de todas.
    Nunca apaga linhas. Retorna contadores."""
    import parser as offer_parser
    from text_utils import normalize

    rows = conn.execute(
        "SELECT id, chat_id, message_id, title, title_norm, price, raw_text FROM offers"
        " ORDER BY chat_id, message_id").fetchall()
    groups: dict[tuple[int, int], list] = {}
    for r in rows:
        groups.setdefault((r[1], r[2]), []).append(r)
    stats = {"rows": len(rows), "messages": len(groups), "titles_changed": 0,
             "kept": 0, "conflicts": 0}
    title_updates: list[tuple] = []
    search_updates: list[tuple] = []
    for (chat_id, _msg_id), group in groups.items():
        if chat_id == 0:  # observação manual: o título é o que o usuário digitou
            search_updates += [(r[4], r[0]) for r in group]
            continue
        parsed = offer_parser.extract_offers(group[0][6])
        multi = len(parsed) > 1
        for r in group:
            row_id, title, title_norm, price, raw = r[0], r[3], r[4], r[5], r[6]
            same_price_rows = sum(1 for g in group if abs(g[5] - price) < 0.005)
            cands = [o for o in parsed if abs(o.price - price) < 0.005]
            if len(cands) == 1 and same_price_rows == 1:
                new_title = cands[0].title
                new_norm = normalize(new_title)
                if new_title != title and new_norm:
                    title_updates.append((new_title, new_norm, row_id))
                    title, title_norm = new_title, new_norm
            else:
                stats["kept"] += 1
            search_updates.append((build_search_norm(title, raw, multi) or title_norm, row_id))
    for t in title_updates:
        cur = conn.execute("UPDATE OR IGNORE offers SET title = ?, title_norm = ? WHERE id = ?", t)
        if cur.rowcount:
            stats["titles_changed"] += 1
        else:  # já existe linha igual (mesma mensagem/preço/título): mantém a antiga
            stats["conflicts"] += 1
    conn.executemany("UPDATE offers SET search_norm = ? WHERE id = ?", search_updates)
    return stats


def _migrate(conn: sqlite3.Connection) -> None:
    """Migrações idempotentes, rodadas ao abrir o banco.

    1. Estrutura (sempre): coluna offers.search_norm (a tabela messages vem do SCHEMA).
    2. schema_version < 2: apaga 'backfill_done' para o próximo backfill reler a janela
       inteira de BACKFILL_DAYS uma vez (agora guardando todas as mensagens; duplicadas
       são ignoradas pelas restrições UNIQUE).
    3. parser_version diferente da do parser atual: reprocessa os títulos (reparse_offers).
    Passos 2 e 3 rodam numa única transação: se algo falhar (ou o programa for fechado
    no meio), nada é gravado e a migração roda de novo na próxima inicialização."""
    import logging

    import parser as offer_parser

    log = logging.getLogger(__name__)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(offers)")}
    if "search_norm" not in cols:
        conn.execute("ALTER TABLE offers ADD COLUMN search_norm TEXT")
        conn.commit()

    version = int(_meta_get(conn, "schema_version") or 0)
    parser_version = _meta_get(conn, "parser_version")
    if version >= SCHEMA_VERSION and parser_version == str(offer_parser.PARSER_VERSION):
        return
    try:
        conn.execute("BEGIN IMMEDIATE")
        if version < 2:
            conn.execute("DELETE FROM meta WHERE key = 'backfill_done'")
            log.info("Banco migrado: o próximo backfill relerá os últimos %s dias.",
                     config.BACKFILL_DAYS)
        if parser_version != str(offer_parser.PARSER_VERSION):
            stats = reparse_offers(conn)
            _meta_set(conn, "parser_version", str(offer_parser.PARSER_VERSION))
            log.info("Ofertas reprocessadas com o parser v%s: %s",
                     offer_parser.PARSER_VERSION, stats)
        _meta_set(conn, "schema_version", str(SCHEMA_VERSION))
        conn.commit()
    except Exception:
        conn.rollback()
        log.exception("Falha ao migrar o banco; tentará de novo na próxima inicialização.")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_offer(r: sqlite3.Row) -> Offer:
    return Offer(
        id=r["id"], chat_id=r["chat_id"], chat_title=r["chat_title"],
        message_id=r["message_id"], posted_at=datetime.fromisoformat(r["posted_at"]),
        title=r["title"], price=r["price"], link=r["link"], raw_text=r["raw_text"],
    )


def _row_to_alert(r: sqlite3.Row) -> Alert:
    return Alert(
        id=r["id"], query=r["query"], query_norm=r["query_norm"],
        target_price=r["target_price"],
        created_at=datetime.fromisoformat(r["created_at"]), active=bool(r["active"]),
    )


# ---------------------------------------------------------------- offers
def insert_offer(chat_id: int, chat_title: str, message_id: int, posted_at: datetime,
                 title: str, title_norm: str, price: float, link: str | None,
                 raw_text: str, search_norm: str | None = None) -> int | None:
    """Insere uma oferta. Retorna o id, ou None se já existia (duplicada).

    search_norm: texto normalizado para busca; se None, é calculado do título + bloco do
    produto do raw_text (ver build_search_norm)."""
    if search_norm is None:
        search_norm = build_search_norm(title, raw_text) or title_norm
    with _lock:
        cur = get_conn().execute(
            "INSERT OR IGNORE INTO offers (chat_id, chat_title, message_id, posted_at, title,"
            " title_norm, price, link, raw_text, search_norm) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (chat_id, chat_title, message_id, posted_at.astimezone(timezone.utc).isoformat(),
             title, title_norm, price, link, raw_text, search_norm),
        )
        get_conn().commit()
        return cur.lastrowid if cur.rowcount else None


def insert_manual_offer(
    title: str,
    price: float,
    link: str | None = None,
    chat_title: str = "Manual",
    posted_at: datetime | None = None,
    raw_text: str | None = None,
) -> int:
    """Registra uma observação manual de preço (chat_id=0) e retorna o id da oferta."""
    from text_utils import normalize

    clean_title = " ".join((title or "").split())
    title_norm = normalize(clean_title)
    if not title_norm:
        raise ValueError("Informe o nome do produto.")
    try:
        price_val = float(price)
    except (TypeError, ValueError):
        raise ValueError("Preço inválido.") from None
    if not math.isfinite(price_val) or price_val <= 0:
        raise ValueError("O preço precisa ser maior que zero.")

    clean_chat_title = " ".join((chat_title or "").split()) or "Manual"
    clean_link = (link or "").strip() or None
    clean_raw = (raw_text if raw_text is not None else clean_title).strip() or clean_title
    ts = (posted_at or datetime.now(timezone.utc)).astimezone(timezone.utc)

    with _lock:
        conn = get_conn()
        row = conn.execute(
            "SELECT COALESCE(MIN(message_id), 0) AS min_id FROM offers WHERE chat_id = 0"
        ).fetchone()
        next_msg_id = min(0, int(row["min_id"] or 0)) - 1
        cur = conn.execute(
            "INSERT INTO offers (chat_id, chat_title, message_id, posted_at, title,"
            " title_norm, price, link, raw_text, search_norm) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                0,
                clean_chat_title,
                next_msg_id,
                ts.isoformat(),
                clean_title,
                title_norm,
                price_val,
                clean_link,
                clean_raw,
                title_norm,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def recent_offers(limit: int = 50, since: datetime | None = None) -> list[Offer]:
    """Ofertas mais recentes (ordem decrescente de posted_at, id)."""
    if limit <= 0:
        return []
    with _lock:
        conn = get_conn()
        if since is None:
            rows = conn.execute(
                "SELECT * FROM offers ORDER BY posted_at DESC, id DESC LIMIT ?",
                (int(limit),),
            )
        else:
            rows = conn.execute(
                "SELECT * FROM offers WHERE posted_at >= ? ORDER BY posted_at DESC, id DESC LIMIT ?",
                (since.astimezone(timezone.utc).isoformat(), int(limit)),
            )
        return [_row_to_offer(r) for r in rows]


def _like_terms(terms_norm: list[str]) -> tuple[str, list[str]]:
    """Cláusula AND de LIKEs sobre o texto de busca (search_norm; title_norm em linhas
    antigas sem search_norm)."""
    sql = ""
    params: list[str] = []
    for t in terms_norm:
        sql += " AND COALESCE(search_norm, title_norm) LIKE ? ESCAPE '\\'"
        params.append("%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    return sql, params


def search_offers(terms_norm: list[str], since: datetime) -> list[Offer]:
    """Ofertas desde `since` cujo texto de busca (search_norm = título + bloco do produto
    da mensagem) contém TODOS os termos (AND, substring)."""
    where, terms_params = _like_terms(terms_norm)
    sql = "SELECT * FROM offers WHERE posted_at >= ?" + where + " ORDER BY posted_at DESC"
    params: list = [since.astimezone(timezone.utc).isoformat(), *terms_params]
    with _lock:
        return [_row_to_offer(r) for r in get_conn().execute(sql, params)]


# ---------------------------------------------------------------- alerts
def add_alert(query: str, query_norm: str, target_price: float) -> int:
    with _lock:
        cur = get_conn().execute(
            "INSERT INTO alerts (query, query_norm, target_price, created_at) VALUES (?,?,?,?)",
            (query, query_norm, target_price, _now()),
        )
        get_conn().commit()
        return cur.lastrowid


def list_alerts(active_only: bool = True) -> list[Alert]:
    sql = "SELECT * FROM alerts" + (" WHERE active = 1" if active_only else "") + " ORDER BY id"
    with _lock:
        return [_row_to_alert(r) for r in get_conn().execute(sql)]


def get_alert_query_norm(alert_id: int) -> str | None:
    with _lock:
        r = get_conn().execute("SELECT query_norm FROM alerts WHERE id = ?", (alert_id,)).fetchone()
        return r["query_norm"] if r else None


def deactivate_alert(alert_id: int) -> bool:
    with _lock:
        cur = get_conn().execute("UPDATE alerts SET active = 0 WHERE id = ?", (alert_id,))
        get_conn().commit()
        return cur.rowcount > 0


def _insert_hit(conn: sqlite3.Connection, alert_id: int, offer_id: int) -> bool:
    cur = conn.execute(
        "INSERT OR IGNORE INTO alert_hits (alert_id, offer_id, sent_at) VALUES (?,?,?)",
        (alert_id, offer_id, _now()),
    )
    conn.commit()
    return cur.rowcount > 0


def record_alert_hit(alert_id: int, offer_id: int) -> bool:
    """Registra que o alerta disparou para esta oferta. False se já tinha disparado."""
    with _lock:
        return _insert_hit(get_conn(), alert_id, offer_id)


def delete_alert_hit(alert_id: int, offer_id: int) -> None:
    """Desfaz record_alert_hit (ex.: envio falhou), permitindo nova tentativa."""
    with _lock:
        get_conn().execute("DELETE FROM alert_hits WHERE alert_id = ? AND offer_id = ?",
                           (alert_id, offer_id))
        get_conn().commit()


def _recent_hit(conn: sqlite3.Connection, alert_id: int, title_norm: str, price: float,
                since: datetime) -> bool:
    r = conn.execute(
        "SELECT 1 FROM alert_hits h JOIN offers o ON o.id = h.offer_id"
        " WHERE h.alert_id = ? AND o.title_norm = ? AND ABS(o.price - ?) < 0.005"
        " AND h.sent_at >= ? LIMIT 1",
        (alert_id, title_norm, price, since.astimezone(timezone.utc).isoformat()),
    ).fetchone()
    return r is not None


def recent_hit_exists(alert_id: int, title_norm: str, price: float, since: datetime) -> bool:
    """True se o alerta já disparou desde `since` para uma oferta com o mesmo título
    normalizado e preço (mesma promoção repostada em outro grupo)."""
    with _lock:
        return _recent_hit(get_conn(), alert_id, title_norm, price, since)


def claim_alert_hit(alert_id: int, offer_id: int, title_norm: str, price: float,
                    since: datetime) -> bool:
    """recent_hit_exists + record_alert_hit numa única aquisição do lock (atômico entre
    threads). True = este chamador "ganhou" o envio (hit registrado); False = a mesma
    promoção já foi avisada desde `since` ou esta oferta já tinha hit."""
    with _lock:
        conn = get_conn()
        if _recent_hit(conn, alert_id, title_norm, price, since):
            return False
        return _insert_hit(conn, alert_id, offer_id)


# ---------------------------------------------------------------- meta
def get_meta(key: str) -> str | None:
    with _lock:
        r = get_conn().execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return r["value"] if r else None


def set_meta(key: str, value: str) -> None:
    with _lock:
        get_conn().execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))
        get_conn().commit()


# ---------------------------------------------------------------- GUI
def stats() -> dict:
    """Totais para a GUI: ofertas, grupos distintos e data da oferta mais recente."""
    with _lock:
        r = get_conn().execute(
            "SELECT COUNT(*) AS n, COUNT(DISTINCT chat_id) AS g, MAX(posted_at) AS last"
            " FROM offers").fetchone()
    last = datetime.fromisoformat(r["last"]) if r["last"] else None
    return {"total_offers": int(r["n"] or 0), "groups": int(r["g"] or 0), "last_offer_at": last}


SUGGEST_MAX = 200


def suggest_titles(prefix: str, limit: int = 8) -> list[str]:
    """Títulos distintos (mais recentes primeiro) cujo texto de busca (search_norm =
    título + bloco do produto) contém todas as palavras digitadas. [] se < 2 caracteres.
    `limit` é limitado a SUGGEST_MAX."""
    from text_utils import normalize

    norm = normalize(prefix or "")
    if len(norm) < 2 or limit <= 0:
        return []
    where, params = _like_terms(norm.split())
    with _lock:
        rows = get_conn().execute(
            "SELECT title, MAX(posted_at) AS last FROM offers"
            " WHERE 1=1" + where + " GROUP BY title_norm"
            " ORDER BY last DESC LIMIT ?", (*params, min(int(limit), SUGGEST_MAX))).fetchall()
    return [r["title"] for r in rows]


# ---------------------------------------------------------------- mensagens (diagnóstico)
def insert_message(chat_id: int, message_id: int, chat_title: str, posted_at: datetime,
                   text: str, parsed_count: int) -> None:
    """Guarda (ou atualiza) uma mensagem de grupo com o nº de ofertas que o parser extraiu."""
    with _lock:
        conn = get_conn()
        conn.execute(
            "INSERT INTO messages (chat_id, message_id, chat_title, posted_at, text, parsed_count)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT(chat_id, message_id) DO UPDATE SET"
            " chat_title = excluded.chat_title, text = excluded.text,"
            " parsed_count = excluded.parsed_count",
            (chat_id, message_id, chat_title, posted_at.astimezone(timezone.utc).isoformat(),
             text, int(parsed_count)),
        )
        conn.commit()


@dataclass
class StoredMessage:
    chat_id: int
    message_id: int
    chat_title: str
    posted_at: datetime
    text: str
    parsed_count: int


def unparsed_samples(chat_id: int | None = None, limit: int = 20,
                     price_hint_only: bool = False) -> list[StoredMessage]:
    """Mensagens guardadas em que o parser não achou oferta (mais recentes primeiro).
    price_hint_only=True: só as que têm "$" ou "R$" (prováveis ofertas perdidas)."""
    if limit <= 0:
        return []
    sql = "SELECT * FROM messages WHERE parsed_count = 0"
    params: list = []
    if chat_id is not None:
        sql += " AND chat_id = ?"
        params.append(chat_id)
    if price_hint_only:
        sql += " AND text LIKE '%$%'"
    sql += " ORDER BY posted_at DESC LIMIT ?"
    params.append(int(limit))
    with _lock:
        rows = get_conn().execute(sql, params).fetchall()
    return [StoredMessage(r["chat_id"], r["message_id"], r["chat_title"],
                          datetime.fromisoformat(r["posted_at"]), r["text"], r["parsed_count"])
            for r in rows]


def message_stats() -> list[dict]:
    """Por grupo: mensagens guardadas, com oferta e sem oferta (para diagnóstico)."""
    with _lock:
        rows = get_conn().execute(
            "SELECT chat_id, MAX(chat_title) AS chat_title, COUNT(*) AS n,"
            " SUM(parsed_count > 0) AS parsed FROM messages GROUP BY chat_id"
            " ORDER BY n DESC").fetchall()
    return [{"chat_id": r["chat_id"], "chat_title": r["chat_title"], "messages": r["n"],
             "with_offers": int(r["parsed"] or 0),
             "without_offers": r["n"] - int(r["parsed"] or 0)} for r in rows]
