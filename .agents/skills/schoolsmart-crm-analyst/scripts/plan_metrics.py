#!/usr/bin/env python3
"""План точечных изменений и контрольные суммы подтверждённых фактов. Ввод JSON, вывод JSON."""

import argparse
import json
import math
from pathlib import Path

MAIL = ("Отправлено", "Доставлено", "Открыто", "Клики", "Регистрации",
        "Отписки", "Жалобы на спам", "Оплаты", "Деньги")
POST = ("Регистрации", "Охват", "Просмотры", "Клики", "Реакции", "Комментарии", "Репосты")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identifier(row):
    key = row["key"]
    require(isinstance(key, str) and key.strip() == key and key, "Нужен непустой устойчивый ключ")
    return key


def letter(n):
    result = ""
    while n:
        n, digit = divmod(n - 1, 26)
        result = chr(65 + digit) + result
    return result


def index_rows(rows):
    by_key = {}
    used = set()
    for row in rows:
        key, number = identifier(row), row["row"]
        require(type(number) is int and number >= 2, f"{key} — неверный номер строки")
        require(key not in by_key and number not in used, f"{key} — повтор ключа или номера строки")
        require(isinstance(row["cells"], dict), f"{key} — нужны прочитанные ячейки")
        by_key[key] = row
        used.add(number)
    return by_key


def collect(groups, name, kind, metrics):
    group = groups.setdefault(name, {"identified_placements": 0, "records": 0,
                                    "registration_records": 0, "registrations": None})
    group["records"] += 1
    if kind != "channel":
        group["identified_placements"] += 1
    count = metrics.get("Регистрации")
    if count is not None:
        group["registration_records"] += 1
        group["registrations"] = (group["registrations"] or 0) + count


def check_registration_transfer(transfer, journal, headers, rows, facts):
    require(journal == "posts", "Перенос регистраций проверяется в графике постов")
    require(isinstance(transfer, dict), "Нужны данные переноса регистраций")
    for field in ("event", "window", "source"):
        value = transfer.get(field)
        require(isinstance(value, str) and value.strip(), f"Перенос — заполните {field}")

    registration_headers = [name for name in headers if name in ("Рег", "Регистрации")]
    require(len(registration_headers) == 1, "Перенос — нужна одна колонка регистраций")
    header = registration_headers[0]
    channel = transfer["channel"]
    channel_key, channel_before = identifier(channel), channel["before"]
    require(type(channel_before) is int and channel_before >= 0, "Нужен исходный счётчик канала")
    channel_fact = facts.get(channel_key)
    require(channel_fact is not None and channel_fact["kind"] == "channel",
            f"{channel_key} — нужен факт для канального агрегата")

    posts = transfer["posts"]
    require(isinstance(posts, list) and posts, "Нужны посты, которым передаются регистрации")
    moves, used = [], {channel_key}
    for post in posts:
        key, before, moved = identifier(post), post["before"], post["moved"]
        require(key not in used, f"{key} — повтор ключа в переносе")
        used.add(key)
        require(before is None or (type(before) is int and before >= 0),
                f"{key} — неверное исходное число")
        require(type(moved) is int and moved > 0, f"{key} — укажите число переносимых регистраций")
        fact = facts.get(key)
        require(fact is not None and fact["kind"] == "post", f"{key} — нужен факт конкретного поста")
        require(fact["product"] == channel_fact["product"] and fact["transport"] == channel_fact["transport"],
                f"{key} — продукт и транспорт должны совпадать с агрегатом")
        moves.append((key, before, (before or 0) + moved))
    moved_total = sum(after - (before or 0) for _, before, after in moves)
    require(moved_total <= channel_before, f"{channel_key} — перенос больше исходного агрегата")
    moves.insert(0, (channel_key, channel_before, channel_before - moved_total))

    results = []
    for key, before, after in moves:
        require(facts[key]["metrics"].get("Регистрации") == after,
                f"{key} — факт должен содержать итоговое число {after} после переноса")
        row = rows.get(key)
        if row is None:
            require(before is None, f"{key} — нужна существующая строка с исходным числом")
            current = None
        else:
            require(header in row["cells"], f"{key} — перечитайте ячейку регистраций")
            current = row["cells"][header]
            if current == "":
                current = None
            require(current is None or (type(current) is int and current >= 0),
                    f"{key} — текущая ячейка должна содержать число или быть пустой")
        require(current == before or current == after,
                f"{key} — текущий счётчик расходится с обоими состояниями переноса")
        results.append({"key": key, "before": before, "current": current, "after": after,
                        "row": row["row"] if row else None})

    pending = sum(item["current"] != item["after"] for item in results)
    state = "planned" if pending == len(results) else "partial" if pending else "applied"
    total_before = sum(item["before"] or 0 for item in results)
    total_after = sum(item["after"] for item in results)
    current_total = sum(item["current"] or 0 for item in results)
    return {
        "event": transfer["event"], "window": transfer["window"], "source": transfer["source"],
        "state": state, "moved": moved_total, "total_before": total_before, "total_current": current_total,
        "total_after": total_after, "delta_from_current": total_after - current_total, "rows": results,
    }


def plan(data):
    journal, headers = data["journal"], data["headers"]
    require(journal in ("mail", "posts"), "journal должен быть mail или posts")
    require(isinstance(headers, list) and headers, "Нужна текущая шапка от A")
    rows = index_rows(data["rows"])
    facts = {}
    output = {"records": [], "by_product": {}, "by_transport": {}, "by_product_transport": {}}
    for fact in data["facts"]:
        key, kind = identifier(fact), fact["kind"]
        require(key not in facts, f"{key} — повтор факта")
        facts[key] = fact
        require(kind in (("mail",) if journal == "mail" else ("post", "channel")), f"{key} — неверный вид")
        require(isinstance(fact["source"], str) and fact["source"].strip(), f"{key} — нужен источник")
        transport = fact["transport"]
        require(isinstance(transport, str) and transport.strip(), f"{key} — нужен транспорт")
        product = fact["product"] or "Продукт не указан"
        metrics = fact["metrics"]
        require(isinstance(metrics, dict), f"{key} — нужны показатели")
        existing = rows.get(key)
        record = {"key": key, "source": fact["source"], "row": existing["row"] if existing else None,
                  "changes": {}, "unresolved": {}}
        if fact.get("note"):
            record["note"] = fact["note"]
        for metric, value in metrics.items():
            require(metric in (MAIL if journal == "mail" else POST), f"{key} — неизвестный показатель {metric}")
            if kind == "channel":
                require(metric == "Регистрации", f"{key} — агрегат по каналу предназначен для регистраций")
            if value is None:
                continue
            money = metric == "Деньги"
            valid = (type(value) in (int, float) and math.isfinite(value)) if money else (type(value) is int and value >= 0)
            require(valid, f"{key} — неверное значение {metric}")
            aliases = ("Рег", "Регистрации") if metric == "Регистрации" else (metric,)
            positions = [i for i, name in enumerate(headers, 1) if name in aliases]
            if len(positions) != 1:
                record["unresolved"][metric] = "Нужна одна однозначная колонка в текущей шапке"
                continue
            position = positions[0]
            field = headers[position - 1]
            if existing is None:
                record["changes"][field] = {"column": letter(position), "value": value}
                continue
            if field not in existing["cells"]:
                record["unresolved"][metric] = "Текущее содержимое ячейки не прочитано"
                continue
            old = existing["cells"][field]
            if isinstance(old, str) and old.startswith("="):
                record["unresolved"][metric] = "В ячейке формула"
            elif old is None or old == "" or type(old) not in (int, float) or old != value:
                record["changes"][field] = {"cell": letter(position) + str(existing["row"]),
                                            "old": old, "value": value}
                if type(old) in (int, float) and value < old:
                    record["changes"][field]["review"] = "Счётчик снизился. Сверьте окно и основание корректировки."
                elif old not in (None, "") and type(old) not in (int, float):
                    record["changes"][field]["review"] = "Прежнее значение нечисловое. Проверьте содержимое ячейки."
        output["records"].append(record)
        collect(output["by_product"], product, kind, metrics)
        collect(output["by_transport"], transport, kind, metrics)
        collect(output["by_product_transport"].setdefault(product, {}), transport, kind, metrics)
    if "registration_transfer" in data:
        output["registration_transfer"] = check_registration_transfer(
            data["registration_transfer"], journal, headers, rows, facts
        )
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        with args.input.open(encoding="utf-8-sig") as stream:
            output = plan(json.load(stream))
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f"Ошибка исходных данных — {error}\n")
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
