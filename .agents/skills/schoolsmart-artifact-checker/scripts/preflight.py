#!/usr/bin/env python3
"""Local, read-only hints for Russian copy and OCR comparison."""

import argparse
import difflib
import json
import re
import unicodedata as ud
from pathlib import Path


WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
ADDRESS = re.compile(r"https?://[^\s<>]+|[\w.+-]+@[\w.-]+\.[\w-]+", re.I)
PLACEHOLDER = re.compile(
    r"\{\{[^{}\n]+\}\}|\[(?:TODO\b[^\]\n]*|"
    r"(?:вставить|уточнить|добавить|подставить|имя|ссылка)\b[^\]\n]*)\]|"
    r"\b(?:TODO|FIXME|TBD)\b|\b(?:как языковая модель|как искусственный интеллект)\b",
    re.I,
)
STYLE = re.compile(
    r"\b(?:в современном мире|в мире, где|в эпоху перемен|вывести на новый уровень|раскрыть потенциал|"
    r"важно (?:отметить|осознать|понимать)|стоит отметить|"
    r"подводя итог|давайте разбер[её]мся|это не про)\b",
    re.I,
)
EDITORIAL_STYLE = re.compile(
    r"\b(?:знакомая ситуация|представьте обычную неделю|в конечном сч[её]те|"
    r"играет ключевую роль|выйти на новый уровень|от хаоса к системе|"
    r"эксперты сходятся во мнении|в рамках мероприятия|в случае, если)\b",
    re.I,
)
LONG_DASH = re.compile("\u2014")
REPEATED_WORD = re.compile(r"\b([а-яё]{2,})[ \t]+\1\b", re.I)
# Joiners used by emoji are intentionally excluded. Invisible signals may be valid.
INVISIBLE = frozenset("\u00ad\u061c\u200b\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
                      "\u2060\u2066\u2067\u2068\u2069\ufeff")


def read(path):
    return path.read_text(encoding="utf-8-sig")


def scripts_in(word):
    return {ud.name(c, "").split(" ", 1)[0] for c in word}


def scan(value, editorial=False):
    findings, previous = [], {}
    patterns = [
        (PLACEHOLDER, "T13", "Проверьте, не осталась ли служебная вставка."),
        (STYLE, "T07", "Проверьте, добавляет ли эта формула смысл в контексте."),
        (REPEATED_WORD, "T12", "Смежный повтор слова: проверьте, не опечатка ли это."),
    ]
    if editorial:
        patterns.extend([
            (EDITORIAL_STYLE, "T07", "Проверьте формулу по правилам простой речи."),
            (LONG_DASH, "T14", "Перестройте фразу или подтвердите точную цитату либо название."),
        ])

    for number, line in enumerate(value.split("\n"), 1):
        def add(rule, column, sample, hint):
            findings.append({"id": rule, "line": number, "column": column + 1,
                             "sample": sample, "hint": hint})

        addresses = [m.span() for m in ADDRESS.finditer(line)]
        for m in WORD.finditer(line):
            if any(m.start() < end and m.end() > start for start, end in addresses):
                continue
            if {"LATIN", "CYRILLIC"} <= scripts_in(m[0]):
                add("L01", m.start(), m[0], "Латиница и кириллица внутри одного слова.")

        for i, c in enumerate(line):
            if c == "\ufffd":
                add("L02", i, c, "U+FFFD: символ замены, проверьте оригинал.")
            elif c in INVISIBLE:
                add("L02", i, f"U+{ord(c):04X}", "Невидимый символ: проверьте назначение.")

        for pattern, rule, hint in patterns:
            for m in pattern.finditer(line):
                if not any(m.start() < end and m.end() > start for start, end in addresses):
                    add(rule, m.start(), m[0], hint)

        normalized = " ".join(ud.normalize("NFC", line).casefold().split())
        if len(normalized) >= 30 and len(normalized.split()) >= 5:
            if normalized in previous:
                add("T09", len(line) - len(line.lstrip()), line.strip(),
                    f"Строка повторяет строку {previous[normalized]}; проверьте функцию повтора.")
            else:
                previous[normalized] = number

    return sorted(findings, key=lambda f: (f["line"], f["column"], f["id"]))


def compare(expected, observed):
    def normalize(value):
        return " ".join(ud.normalize("NFC", value).split())

    source, actual = normalize(expected), normalize(observed)
    if not source:
        raise ValueError("Эталон пуст: нечего сверять.")
    diffs = []
    for op, a, b, c, d in difflib.SequenceMatcher(
        None, source, actual, autojunk=False
    ).get_opcodes():
        if op == "equal":
            continue
        diffs.append({
            "operation": op, "expected_position": a + 1, "observed_position": c + 1,
            "expected": source[a:b], "observed": actual[c:d],
            "expected_context": source[max(0, a - 15):b + 15],
        })
    return {"observed_empty": not actual, "differences": diffs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    text = sub.add_parser("text")
    text.add_argument("file", type=Path)
    text.add_argument("--editorial", action="store_true",
                      help="Дополнительные сигналы для текста, который увидит читатель.")
    diff = sub.add_parser("compare")
    diff.add_argument("expected", type=Path)
    diff.add_argument("observed", type=Path)
    args = parser.parse_args()
    try:
        if args.mode == "text":
            value = read(args.file)
            if not value.strip():
                raise ValueError("Текст пуст: проверка невозможна.")
            result = {"file": str(args.file), "signals": scan(value, editorial=args.editorial),
                      "scope": "Только формальные сигналы. Смысл, факты и стиль требуют чтения."}
        else:
            result = {"expected": str(args.expected), "observed": str(args.observed),
                      **compare(read(args.expected), read(args.observed)),
                      "scope": "NFC и свёртка пробелов; регистр, знаки и буквы сохранены. "
                               "Сверьте по оригиналу: OCR тоже ошибается."}
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
