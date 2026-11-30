"""Pure parsers for /keywords and /location arguments (no aiogram) — unit-testable."""

from ..models import UserPrefs


class CommandError(ValueError):
    pass


def _items(text: str) -> list[str]:
    return [x.strip() for x in text.split(",") if x.strip()]


def _add(target: list[str], items: list[str]) -> list[str]:
    lower = {t.lower() for t in target}
    return target + [i for i in items if i.lower() not in lower]


def _remove(target: list[str], items: list[str]) -> list[str]:
    drop = {i.lower() for i in items}
    return [t for t in target if t.lower() not in drop]


def _list_op(prefs: UserPrefs, field: str, op: str, rest: str) -> UserPrefs:
    items = _items(rest)
    if not items:
        raise CommandError("Укажи значения через запятую.")
    current = getattr(prefs, field)
    if op == "add":
        new = _add(current, items)
    elif op == "remove":
        new = _remove(current, items)
    else:
        raise CommandError(f"Неизвестная операция: {op}")
    return prefs.model_copy(update={field: new})


def apply_keywords_command(prefs: UserPrefs, args: str) -> UserPrefs:
    """add a, b | remove a | stop add x | stop remove x | score 7 | autolang on|off"""
    parts = args.strip().split(maxsplit=1)
    if not parts:
        raise CommandError("Пустая команда.")
    head, rest = parts[0].lower(), (parts[1] if len(parts) > 1 else "")
    if head in ("add", "remove"):
        return _list_op(prefs, "keywords", head, rest)
    if head == "stop":
        sub = rest.split(maxsplit=1)
        if len(sub) < 2:
            raise CommandError("Формат: stop add слово  /  stop remove слово")
        return _list_op(prefs, "stop_words", sub[0].lower(), sub[1])
    if head == "score":
        try:
            score = int(rest)
        except ValueError:
            raise CommandError("Формат: score 7") from None
        if not 1 <= score <= 10:
            raise CommandError("Порог должен быть от 1 до 10.")
        return prefs.model_copy(update={"min_score": score})
    if head == "autolang":
        if rest.lower() not in ("on", "off"):
            raise CommandError("Формат: autolang on|off")
        return prefs.model_copy(update={"auto_language": rest.lower() == "on"})
    raise CommandError("Не понял команду. Пример: /keywords add Python, SQL")


def apply_location_command(prefs: UserPrefs, args: str) -> UserPrefs:
    """add X | remove X | format add X | format remove X"""
    parts = args.strip().split(maxsplit=1)
    if not parts:
        raise CommandError("Пустая команда.")
    head, rest = parts[0].lower(), (parts[1] if len(parts) > 1 else "")
    if head in ("add", "remove"):
        return _list_op(prefs, "locations", head, rest)
    if head == "format":
        sub = rest.split(maxsplit=1)
        if len(sub) < 2:
            raise CommandError("Формат: format add Junior  /  format remove Junior")
        return _list_op(prefs, "role_formats", sub[0].lower(), sub[1])
    raise CommandError("Не понял команду. Пример: /location add Mainz")
