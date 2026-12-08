from __future__ import annotations

import importlib
import math
import pkgutil
import sys

import backend.platforms as platforms_pkg
from backend.core.models import CANONICAL_WAVE_KEYS
from backend.platforms.base import PlatformCartridge

_SKIP_MODULES: frozenset[str] = frozenset({"base", "registry"})
_FROZEN_FALLBACK_MODULES: tuple[str, ...] = ("pwitter", "veddit")


class CartridgeRegistry:
    def __init__(self) -> None:
        self._cartridges: dict[str, PlatformCartridge] = {}

    def register(self, cartridge: PlatformCartridge) -> None:
        if not isinstance(cartridge, PlatformCartridge):
            raise TypeError(
                f"Object {cartridge!r} does not satisfy PlatformCartridge protocol"
            )
        pid = cartridge.platform_id
        if not pid or ":" in pid:
            raise ValueError(f"Invalid platform_id: {pid!r}")
        if pid in self._cartridges:
            raise ValueError(f"Duplicate platform_id registered: {pid!r}")

        prefix = f"{pid}:"
        if not cartridge.default_spaces:
            raise ValueError(f"Cartridge {pid!r} must define at least one default_space")
        for space_tpl in cartridge.default_spaces:
            sid_tpl = space_tpl.get("space_id_template", "")
            if not sid_tpl.startswith(prefix):
                raise ValueError(
                    f"default_space template {sid_tpl!r} must start with {prefix!r}"
                )

        allowed = set(cartridge.allowed_node_types)
        titled = set(cartridge.titled_node_types)
        if not titled.issubset(allowed):
            raise ValueError(
                f"titled_node_types {titled - allowed} not in allowed_node_types for {pid!r}"
            )

        missing_waves = set(CANONICAL_WAVE_KEYS) - set(cartridge.wave_action_weights.keys())
        if missing_waves:
            raise ValueError(
                f"Cartridge {pid!r} missing wave_action_weights for: {sorted(missing_waves)}"
            )
        for wave_key, weights in cartridge.wave_action_weights.items():
            if not weights:
                raise ValueError(f"Empty wave_action_weights[{wave_key!r}] for {pid!r}")
            invalid_types = set(weights.keys()) - allowed
            if invalid_types:
                raise ValueError(
                    f"Invalid node types {invalid_types} in wave_action_weights[{wave_key!r}] for {pid!r}"
                )
            if any(w < 0.0 for w in weights.values()):
                raise ValueError(
                    f"Negative weight in wave_action_weights[{wave_key!r}] for {pid!r}"
                )
            total = sum(weights.values())
            if not math.isclose(total, 1.0, abs_tol=1e-6):
                raise ValueError(
                    f"wave_action_weights[{wave_key!r}] for {pid!r} must sum to 1.0, got {total}"
                )

        if cartridge.cross_platform_reference_support:
            if cartridge.cross_platform_ref_node_type not in allowed:
                raise ValueError(
                    f"cross_platform_ref_node_type {cartridge.cross_platform_ref_node_type!r} "
                    f"must be in allowed_node_types for {pid!r}"
                )

        if cartridge.supports_splinter_spaces:
            tpl = cartridge.splinter_naming_template
            if not tpl.startswith(prefix) or "{slug}" not in tpl or "{suffix}" not in tpl:
                raise ValueError(
                    f"splinter_naming_template {tpl!r} for {pid!r} must start with {prefix!r} "
                    f"and include '{{slug}}' and '{{suffix}}'"
                )

        self._cartridges[pid] = cartridge

    def get(self, platform_id: str) -> PlatformCartridge:
        if platform_id not in self._cartridges:
            raise KeyError(f"Unknown platform_id: {platform_id!r}")
        return self._cartridges[platform_id]

    def list_all(self) -> list[PlatformCartridge]:
        return [self._cartridges[k] for k in sorted(self._cartridges.keys())]

    def list_ids(self) -> list[str]:
        return sorted(self._cartridges.keys())


def _discover_frozen_module_names() -> list[str]:
    prefix = "backend.platforms."
    found: list[str] = []
    for finder in sys.meta_path:
        toc = getattr(finder, "toc", None)
        if not toc:
            continue
        for mod_name in sorted(toc):
            if not isinstance(mod_name, str) or not mod_name.startswith(prefix):
                continue
            short = mod_name[len(prefix) :]
            if "." in short or short in _SKIP_MODULES or short.startswith("_"):
                continue
            if short not in found:
                found.append(short)
    return found if found else list(_FROZEN_FALLBACK_MODULES)


def discover_default_cartridges() -> CartridgeRegistry:
    registry = CartridgeRegistry()
    for module_info in pkgutil.iter_modules(platforms_pkg.__path__):
        if module_info.name in _SKIP_MODULES or module_info.name.startswith("_"):
            continue
        module = importlib.import_module(f"backend.platforms.{module_info.name}")
        cartridge = getattr(module, "CARTRIDGE", None)
        if cartridge is not None:
            registry.register(cartridge)

    if getattr(sys, "frozen", False) and not registry.list_ids():
        for mod_name in _discover_frozen_module_names():
            module = importlib.import_module(f"backend.platforms.{mod_name}")
            cartridge = getattr(module, "CARTRIDGE", None)
            if cartridge is not None:
                registry.register(cartridge)

    return registry


_DEFAULT_REGISTRY: CartridgeRegistry | None = None


def get_registry() -> CartridgeRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = discover_default_cartridges()
    return _DEFAULT_REGISTRY


def get_cartridge(platform_id: str) -> PlatformCartridge:
    return get_registry().get(platform_id)


def list_cartridges() -> list[PlatformCartridge]:
    return get_registry().list_all()


def list_platform_ids() -> list[str]:
    return get_registry().list_ids()
