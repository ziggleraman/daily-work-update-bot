"""Shared test helpers: a fake Slack Bolt app/client and a Block Kit validator."""
from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

from bot.deps import Deps
from bot.handlers import register
from config import Settings
from core.memory_store import MemoryStore

TODAY = date(2026, 12, 10)                                 # a Thursday


class FakeApp:
    """Captures handlers registered with @app.command / view / action / event like Bolt does."""
    def __init__(self):
        self.handlers = {}

    def _reg(self, kind):
        def outer(key):
            def deco(fn):
                self.handlers[(kind, key)] = fn
                return fn
            return deco
        return outer

    def __getattr__(self, name):
        if name in ("command", "view", "action", "event"):
            return self._reg(name)
        raise AttributeError(name)


def make_env(manager_ids=("UMGR0001",)):
    store = MemoryStore.with_demo_data(TODAY)
    settings = Settings(manager_ids=tuple(manager_ids), timezone="UTC")
    object.__setattr__(settings, "extras", {})
    app, client = FakeApp(), MagicMock()
    client.users_info.return_value = {"user": {"real_name": "New Person", "name": "np", "profile": {"email": "np@example.com"}}}
    deps = Deps(store, settings)
    # tests control "today" so the demo data lines up
    deps.settings = type("S", (), {"manager_ids": settings.manager_ids, "web_base_url": "http://localhost:5000",
                                   "today": staticmethod(lambda: TODAY)})()
    register(app, deps)
    return app, client, store, deps


def text_value(v):
    return {"value": {"type": "plain_text_input", "value": v}}


def select_value(v):
    return {"value": {"type": "static_select", "selected_option": {"value": v}}}


# ---------------------------------------------------------------- Block Kit validator (Slack's documented limits)
def validate_blocks(blocks, limit=100):
    errors = []
    if len(blocks) > limit:
        errors.append(f"{len(blocks)} blocks > {limit}")
    ids = set()

    def check_text(obj, maxlen, where):
        if obj is None:
            return
        if obj.get("type") not in ("plain_text", "mrkdwn"):
            errors.append(f"{where}: bad text type")
        if not obj.get("text"):
            errors.append(f"{where}: empty text")
        if len(obj.get("text", "")) > maxlen:
            errors.append(f"{where}: text {len(obj['text'])} > {maxlen}")

    def check_element(el, where):
        t = el.get("type")
        if t == "button":
            check_text(el["text"], 75, f"{where} button")
            if len(el.get("value", "")) > 2000:
                errors.append(f"{where}: button value too long")
            if not el.get("action_id"):
                errors.append(f"{where}: button without action_id")
        if t in ("static_select", "multi_static_select"):
            opts = el.get("options", [])
            if not 0 < len(opts) <= 100:
                errors.append(f"{where}: {len(opts)} options")
            for o in opts:
                check_text(o["text"], 75, f"{where} option")
                if len(o["value"]) > 150:
                    errors.append(f"{where}: option value too long")
            initial = el.get("initial_options") or ([el["initial_option"]] if "initial_option" in el else [])
            for i in initial:
                if i not in opts:
                    errors.append(f"{where}: initial option not in options")
        if t == "plain_text_input":
            if "initial_value" in el and len(el["initial_value"]) > el.get("max_length", 3000):
                errors.append(f"{where}: initial_value longer than max_length")
            check_text(el.get("placeholder"), 150, f"{where} placeholder")

    for n, b in enumerate(blocks):
        where = f"block {n} ({b.get('type')})"
        bid = b.get("block_id")
        if bid:
            if bid in ids:
                errors.append(f"duplicate block_id {bid}")
            ids.add(bid)
        t = b.get("type")
        if t == "section":
            if not b.get("text") and not b.get("fields"):
                errors.append(f"{where}: section needs text or fields")
            check_text(b.get("text"), 3000, where)
            if len(b.get("fields", [])) > 10:
                errors.append(f"{where}: > 10 fields")
            for f in b.get("fields", []):
                check_text(f, 2000, where + " field")
            if b.get("accessory"):
                check_element(b["accessory"], where)
        elif t == "header":
            check_text(b["text"], 150, where)
            if b["text"]["type"] != "plain_text":
                errors.append(f"{where}: header must be plain_text")
        elif t == "actions":
            if not 0 < len(b["elements"]) <= 25:
                errors.append(f"{where}: bad element count")
            for el in b["elements"]:
                check_element(el, where)
        elif t == "context":
            if not 0 < len(b["elements"]) <= 10:
                errors.append(f"{where}: bad element count")
        elif t == "input":
            check_text(b["label"], 2000, where + " label")
            check_element(b["element"], where)
            if not b.get("block_id"):
                errors.append(f"{where}: input needs block_id in this app")
            if not b["element"].get("action_id"):
                errors.append(f"{where}: input element needs action_id")
        elif t != "divider":
            errors.append(f"{where}: unknown block type")
    return errors


def validate_view(view):
    errors = validate_blocks(view["blocks"])
    if view["type"] == "modal":
        for k in ("title", "submit", "close"):
            if k in view and len(view[k]["text"]) > 24:
                errors.append(f"modal {k} longer than 24 chars")
        if len(view.get("private_metadata", "")) > 3000:
            errors.append("private_metadata too long")
    return errors
