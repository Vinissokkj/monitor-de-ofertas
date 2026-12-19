"""Adaptador entre a interface e os módulos do núcleo (ver docs/CONTRACT_GUI.md).

A janela recebe um objeto "backend" com esta interface; os testes usam um falso.
Importações estáticas (sem importlib) para o PyInstaller encontrar tudo.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import alerts
import config
import db
import history
import service


class RealBackend:
    """Implementação que delega para config/db/history/alerts/service."""

    @property
    def base_dir(self) -> Path:
        return Path(config.BASE_DIR)

    # ---------------------------------------------------------------- config
    @property
    def editable_keys(self) -> list[str]:
        return list(config.EDITABLE_KEYS)

    def config_values(self) -> dict[str, str]:
        return dict(config.current_values())

    def config_update(self, values: dict[str, str]) -> None:
        config.update(values)

    def is_telegram_configured(self) -> bool:
        return bool(config.is_telegram_configured())

    # ---------------------------------------------------------------- dados
    def history(self, query: str):
        return history.get_history_data(query)

    def suggest_titles(self, prefix: str, limit: int = 8) -> list[str]:
        return list(db.suggest_titles(prefix, limit))

    def stats(self) -> dict:
        return db.stats()

    def recent_offers(self, limit: int = 50, days: int | None = None) -> list[db.Offer]:
        since = (datetime.now(timezone.utc) - timedelta(days=days)) if days is not None else None
        return db.recent_offers(limit=limit, since=since)

    def record_price(
        self,
        title: str,
        price: float,
        store: str = "Manual",
        link: str | None = None,
    ) -> int:
        if isinstance(price, str):
            token = price.strip()
            if token[:2].lower() == "r$":
                token = token[2:].lstrip(": ")
            parsed = alerts.parse_price(token)
            if parsed is None:
                raise ValueError("Preço inválido.")
            price_val = parsed
        else:
            price_val = price
        return db.insert_manual_offer(
            title=title,
            price=price_val,
            link=link,
            chat_title=store or "Manual",
        )

    def list_alerts(self):
        return db.list_alerts()

    def create_alert(self, query: str, target_price: float) -> int:
        return alerts.create_alert(query, target_price)

    def deactivate_alert(self, alert_id: int) -> bool:
        return db.deactivate_alert(alert_id)

    def parse_price(self, token: str) -> float | None:
        return alerts.parse_price(token)

    # ---------------------------------------------------------------- serviço
    def create_service(self, on_state: Callable[[str, str], None],
                       on_log: Callable[[str], None],
                       on_new_offers: Callable[[int], None]):
        return service.BotService(on_state=on_state, on_log=on_log,
                                  on_new_offers=on_new_offers)
