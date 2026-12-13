# This Python file uses the following encoding: utf-8
"""Generic external plugin loader for OAS.

Loads optional local plugins from ``./plugins/<plugin_name>/plugin.py`` without
requiring any plugin-specific code in the core repository. When ``./plugins``
does not exist, all helpers safely return empty results.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

from module.logger import logger

_LOADED = False
_PLUGINS: list[dict[str, Any]] = []


def _plugins_root() -> Path:
    return Path.cwd() / "plugins"


def load_plugins(force: bool = False) -> list[dict[str, Any]]:
    global _LOADED, _PLUGINS
    if _LOADED and not force:
        return _PLUGINS
    _LOADED = True
    _PLUGINS = []

    root = _plugins_root()
    if not root.is_dir():
        return _PLUGINS

    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith(("_", ".")):
            continue
        plugin_file = entry / "plugin.py"
        if not plugin_file.is_file():
            continue
        mod_name = f"oas_plugin_{entry.name}"
        try:
            entry_str = str(entry.resolve())
            if entry_str not in sys.path:
                sys.path.insert(0, entry_str)
            spec = importlib.util.spec_from_file_location(mod_name, str(plugin_file))
            if spec is None or spec.loader is None:
                continue
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
            meta = mod.register() if hasattr(mod, "register") and callable(mod.register) else getattr(mod, "PLUGIN", None)
            if isinstance(meta, dict):
                meta = dict(meta)
                meta.setdefault("name", entry.name)
                meta.setdefault("root", entry)
                _PLUGINS.append(meta)
                logger.info(f"[PluginLoader] Loaded plugin: {meta['name']}")
        except Exception as exc:
            logger.exception(f"[PluginLoader] Failed to load plugin {entry.name}: {exc}")
    return _PLUGINS


def get_plugin_menus() -> dict[str, list[str]]:
    menus: dict[str, list[str]] = {}
    for p in load_plugins():
        for group, items in (p.get("menus") or {}).items():
            bucket = menus.setdefault(group, [])
            for item in items:
                if item not in bucket:
                    bucket.append(item)
    return menus


def get_plugin_models() -> dict[str, type]:
    models: dict[str, type] = {}
    for p in load_plugins():
        for field_key, model_cls in (p.get("models") or {}).items():
            models[field_key] = model_cls
    return models


def resolve_plugin_task_path(command: str) -> str | None:
    for p in load_plugins():
        tasks = p.get("tasks") or {}
        if command in tasks:
            path = Path(tasks[command])
            if path.is_file():
                return str(path)
        candidate = Path(p["root"]) / "tasks" / command / "script_task.py"
        if candidate.is_file():
            return str(candidate)
    return None


def get_plugin_i18n(lang: str) -> dict[str, str]:
    merged: dict[str, str] = {}
    for p in load_plugins():
        i18n_dir = Path(p.get("i18n_dir") or (Path(p["root"]) / "i18n"))
        fp = i18n_dir / f"{lang}.json"
        if fp.is_file():
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    merged.update(data)
            except Exception as exc:
                logger.warning(f"[PluginLoader] Failed reading i18n {fp}: {exc}")
    return merged


def notify_plugins_script_stop(config_name: str) -> None:
    for p in load_plugins():
        cb = p.get("on_script_stop")
        if callable(cb):
            try:
                cb(config_name)
            except Exception as exc:
                logger.warning(f"[PluginLoader] on_script_stop error in {p.get('name')}: {exc}")


def query_plugin_scrolls(config_name: str, serial: str, activity, record: dict, cached_result: dict | None = None):
    for p in load_plugins():
        cb = p.get("on_scroll_query")
        if callable(cb):
            try:
                res = cb(config_name, serial, activity, record, cached_result)
                if isinstance(res, dict):
                    return res
            except Exception as exc:
                logger.warning(f"[PluginLoader] on_scroll_query error in {p.get('name')}: {exc}")
    return None
