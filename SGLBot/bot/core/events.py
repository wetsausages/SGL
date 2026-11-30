from __future__ import annotations

import inspect
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from bot.core.context import AppContext


AsyncEventHandler = Callable[["AppContext", Any], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class EventSubscription:
    event_name: str
    handler: AsyncEventHandler
    module_name: str


class EventRouter:
    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger
        self._subscriptions: dict[str, list[EventSubscription]] = defaultdict(list)

    def subscribe(
        self,
        event_name: str,
        handler: AsyncEventHandler,
        *,
        module_name: str,
    ) -> None:
        if not inspect.iscoroutinefunction(handler):
            raise TypeError(f"Handler for {event_name} must be async.")

        self._subscriptions[event_name].append(
            EventSubscription(
                event_name=event_name,
                handler=handler,
                module_name=module_name,
            )
        )
        self.logger.debug("Subscribed %s to %s", module_name, event_name)

    async def dispatch(self, context: "AppContext", event_name: str, payload: Any) -> None:
        subscriptions = tuple(self._subscriptions.get(event_name, ()))
        if not subscriptions:
            return

        for subscription in subscriptions:
            try:
                await subscription.handler(context, payload)
            except Exception:
                self.logger.exception(
                    "Unhandled error in %s handler for %s",
                    subscription.module_name,
                    event_name,
                )
