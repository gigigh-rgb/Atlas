"""Диагностика библиотеки Playerok: какие события и поля она реально предоставляет.
Без aiogram; выводит только названия классов и полей, секретов здесь нет."""
import importlib
import importlib.metadata
import enum
import inspect
import pkgutil

PACKAGE = "PlayerokAPI"
KEYWORDS = ("deal", "event", "message", "chat", "item", "user")


def _fields(cls):
    names = list(getattr(cls, "__annotations__", {}) or {})
    names += list(getattr(cls, "__dataclass_fields__", {}) or {})
    names += list(getattr(cls, "model_fields", {}) or {})
    try:
        names += [p for p in inspect.signature(cls.__init__).parameters if p not in ("self", "args", "kwargs")]
    except (TypeError, ValueError):
        pass
    seen = []
    for name in names:
        if name not in seen:
            seen.append(name)
    return seen


def library_report(package=PACKAGE):
    try:
        version = importlib.metadata.version(package)
    except Exception:
        version = "?"
    lines = [f"Библиотека {package} {version}"]
    try:
        module = importlib.import_module(package)
    except Exception as exc:
        return "\n".join(lines + [f"Не удалось импортировать: {exc}"])
    event_type = getattr(module, "EventType", None)
    if event_type is not None:
        members = [m for m in dir(event_type) if not m.startswith("_") and not callable(getattr(event_type, m, None))]
        lines.append("EventType: " + ", ".join(members))
    found = {}

    def scan(mod):
        for name, obj in inspect.getmembers(mod, inspect.isclass):
            if getattr(obj, "__module__", "").startswith(package) and any(k in name.lower() for k in KEYWORDS):
                found[name] = obj

    scan(module)
    for info in pkgutil.walk_packages(getattr(module, "__path__", []), package + "."):
        try:
            scan(importlib.import_module(info.name))
        except Exception:
            continue
    lines.append("")
    for name in sorted(found):
        cls = found[name]
        if isinstance(cls, type) and issubclass(cls, enum.Enum):
            lines.append(f"{name} (значения): " + ", ".join(f"{m.name}={m.value!r}" for m in cls))
            continue
        fields = _fields(cls)
        if fields:
            lines.append(f"{name}: " + ", ".join(fields[:25]))
    return "\n".join(lines)


def chunks(text, size=3500):
    parts, current = [], ""
    for line in text.split("\n"):
        if len(current) + len(line) + 1 > size and current:
            parts.append(current)
            current = ""
        current += line[:size] + "\n"
    if current.strip():
        parts.append(current)
    return parts or ["(пусто)"]
