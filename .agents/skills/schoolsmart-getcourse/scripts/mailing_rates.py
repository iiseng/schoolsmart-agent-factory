#!/usr/bin/env python3
"""Доли по агрегатам сопоставимых email-отправок SchoolSmart, TSV UTF-8."""

import argparse
import csv
import re
import sys
from pathlib import Path


COLUMNS = ("ID", "Отправлено", "Доставлено", "Открыто", "Клики")
RATES = (
    ("Доставляемость", "Доставлено", "Отправлено"),
    ("Открытия от доставленных", "Открыто", "Доставлено"),
    ("Клики от доставленных", "Клики", "Доставлено"),
)


def parse_count(value):
    value = value.strip()
    if not value:
        return None
    if not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+", value):
        raise ValueError("ожидалось целое неотрицательное число или пустая ячейка")
    return int("".join(value.split()))


def read_mailings(stream):
    reader = csv.reader(stream, delimiter="\t", strict=True)
    header = next(reader, [])
    if header:
        header[0] = header[0].lstrip("\ufeff")
    if len(header) != len(COLUMNS) or set(header) != set(COLUMNS):
        raise ValueError("нужны пять столбцов с заголовками " + ", ".join(COLUMNS))
    mailings = {}
    for fields in reader:
        if not any(field.strip() for field in fields):
            continue
        if len(fields) != len(header):
            raise ValueError(f"строка {reader.line_num} — число ячеек отличается от шапки")
        row = dict(zip(header, fields))
        key = row["ID"].strip()
        if not key or key in mailings:
            raise ValueError(f"строка {reader.line_num} — нужен отдельный ID каждой отправки")
        counts = {}
        for column in COLUMNS[1:]:
            try:
                counts[column] = parse_count(row[column])
            except ValueError as error:
                raise ValueError(f"строка {reader.line_num}, {column} — {error}") from error
        for _, event, base in RATES:
            events, population = counts[event], counts[base]
            if events is not None and population is not None and events > population:
                raise ValueError(f"строка {reader.line_num} — «{event}» больше «{base}», сверьте единицу и окно")
        mailings[key] = counts
    if not mailings:
        raise ValueError("в выборке нет отправок")
    return mailings


def rate(events, population):
    if events is None or not population:
        return "—"
    return f"{events}/{population} ({100 * events / population:.2f}%)"


def write_report(mailings, output):
    writer = csv.writer(output, delimiter="\t", lineterminator="\n")
    writer.writerow(["Отправка"] + [label for label, _, _ in RATES])
    for key, counts in mailings.items():
        writer.writerow([key] + [rate(counts[event], counts[base]) for _, event, base in RATES])

    summary = ["Итого по известным парам"]
    coverage = ["Отправок в расчёте"]
    for _, event, base in RATES:
        pairs = [(row[event], row[base]) for row in mailings.values()
                 if row[event] is not None and row[base]]
        summary.append(rate(sum(n for n, _ in pairs), sum(d for _, d in pairs)))
        coverage.append(f"{len(pairs)}/{len(mailings)}")
    writer.writerow(summary)
    writer.writerow(coverage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="локальный TSV с ID и четырьмя счётчиками")
    args = parser.parse_args()
    try:
        with args.file.open(encoding="utf-8-sig", newline="") as stream:
            mailings = read_mailings(stream)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(2, f"Ошибка в исходных данных — {error}\n")
    write_report(mailings, sys.stdout)


if __name__ == "__main__":
    main()
