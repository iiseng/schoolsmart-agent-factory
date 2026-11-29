#!/usr/bin/env python3
"""Сверить согласованное касание и фактическую сборку по локальному JSON."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit


def text_field(record, field, context):
    value = record.get(field) if isinstance(record, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{context}.{field} — нужно непустое строковое значение")
    return value.strip()


def timestamp(value, context):
    try:
        if "T" not in value:
            raise ValueError
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        moment = datetime.fromisoformat(value)
        if moment.utcoffset() is not None:
            return moment
    except ValueError:
        pass
    raise ValueError(f"{context}.send_at — нужны дата и время ISO 8601 со смещением")


def url_parts(value, context):
    try:
        url = urlsplit(value)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or re.search(r"[\s\\\x00-\x1f\x7f]|%(?![0-9a-fA-F]{2})", value)):
            raise ValueError
        port = url.port
        if port is None:
            port = 443 if url.scheme == "https" else 80
        destination = (url.scheme, url.hostname, port, url.path or "/", url.fragment)
        params, utm = {}, {}
        for name, entry in parse_qsl(url.query, keep_blank_values=True, errors="strict"):
            group = utm if name.lower().startswith("utm_") else params
            group.setdefault(name, []).append(entry)
        return (destination, params), utm
    except (ValueError, UnicodeError):
        raise ValueError(f"{context}.url — нужен полный HTTP(S) URL назначения") from None


def check(data):
    touchpoint = text_field(data, "touchpoint", "input")
    approved, built = data.get("expected"), data.get("actual")
    assembly = text_field(built, "assembly", "actual")
    approved_version = text_field(approved, "version", "expected")
    built_version = text_field(built, "version", "actual")
    approved_time = timestamp(text_field(approved, "send_at", "expected"), "expected")
    built_time = timestamp(text_field(built, "send_at", "actual"), "actual")
    approved_url, approved_utm = url_parts(text_field(approved, "url", "expected"), "expected")
    built_url, built_utm = url_parts(text_field(built, "url", "actual"), "actual")

    fields = (
        ("version", approved_version, built_version),
        ("send_at", approved_time, built_time),
        ("url", approved_url, built_url),
        ("utm", approved_utm, built_utm),
    )
    differences = [field for field, expected, actual in fields if expected != actual]
    return {
        "touchpoint": touchpoint,
        "assembly": assembly,
        "status": "mismatch" if differences else "matches",
        "differences": differences,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        with args.input.open(encoding="utf-8-sig") as stream:
            result = check(json.load(stream))
    except (ValueError, OSError) as error:
        parser.exit(2, f"Ошибка исходных данных — {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["differences"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
