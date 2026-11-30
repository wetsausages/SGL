from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from bot.core.context import AppContext


LifecycleHook = Callable[["AppContext"], Awaitable[None]]
T = TypeVar("T")


class BotModule(Protocol):
    name: str

    def register(self, context: "AppContext") -> None:
        ...


class ServiceRegistry:
    def __init__(self) -> None:
        self._services: dict[str, object] = {}

    def register(self, name: str, service: object) -> None:
        if name in self._services:
            raise KeyError(f"Service already registered: {name}")
        self._services[name] = service

    def get(self, name: str, expected_type: type[T]) -> T:
        service = self._services[name]
        if not isinstance(service, expected_type):
            raise TypeError(f"Service {name} is not a {expected_type.__name__}.")
        return service


class ModuleRegistry:
    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger
        self._modules: dict[str, BotModule] = {}
        self._startup_hooks: list[tuple[str, LifecycleHook]] = []
        self._ready_hooks: list[tuple[str, LifecycleHook]] = []
        self._shutdown_hooks: list[tuple[str, LifecycleHook]] = []

    def register(self, module: BotModule, context: "AppContext") -> None:
        if module.name in self._modules:
            raise KeyError(f"Module already registered: {module.name}")

        self._modules[module.name] = module
        module.register(context)
        self.logger.info("Registered module: %s", module.name)

    def add_startup_hook(self, module_name: str, hook: LifecycleHook) -> None:
        self._startup_hooks.append((module_name, hook))

    def add_ready_hook(self, module_name: str, hook: LifecycleHook) -> None:
        self._ready_hooks.append((module_name, hook))

    def add_shutdown_hook(self, module_name: str, hook: LifecycleHook) -> None:
        self._shutdown_hooks.append((module_name, hook))

    async def run_startup(self, context: "AppContext") -> None:
        await self._run_hooks("startup", self._startup_hooks, context)

    async def run_ready(self, context: "AppContext") -> None:
        await self._run_hooks("ready", self._ready_hooks, context)

    async def run_shutdown(self, context: "AppContext") -> None:
        await self._run_hooks("shutdown", self._shutdown_hooks, context)

    async def _run_hooks(
        self,
        hook_name: str,
        hooks: list[tuple[str, LifecycleHook]],
        context: "AppContext",
    ) -> None:
        for module_name, hook in hooks:
            try:
                await hook(context)
            except Exception:
                self.logger.exception(
                    "Unhandled error in %s %s hook",
                    module_name,
                    hook_name,
                )

    def names(self) -> tuple[str, ...]:
        return tuple(self._modules)
