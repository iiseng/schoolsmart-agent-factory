#!/usr/bin/env python3
"""Run the collector offline against synthetic VK API pages."""

import argparse
import datetime as dt
from pathlib import Path

from collect import collect, export, period
from vk_local import VK

GROUP = "schoolsmart_fixture_only"
GROUP_ID = 900000000000000001
SOURCE = f"https://vk.com/{GROUP}"
FIRST, LAST = "2025-02-01", "2025-02-03"


def timestamp(value):
    return int(dt.datetime.fromisoformat(value + "+03:00").timestamp())


def post(post_id, date, text, **fields):
    return {"owner_id": -GROUP_ID, "id": post_id, "date": timestamp(date), "text": text, **fields}


def comment(comment_id, text, **fields):
    return {"id": comment_id, "date": timestamp("2025-02-05T15:00:00"), "text": text, **fields}


def fixture(method, params):
    if method == "groups.getById":
        assert params["group_id"] == GROUP
        return {"groups": [{"id": GROUP_ID, "screen_name": GROUP, "is_closed": 0}]}
    assert params["count"] == 3
    offset = params["offset"]
    if method == "wall.get":
        assert params["filter"] == "owner" and params["domain"] == GROUP
        lesson = post(14, "2025-02-03T18:10:00", "Три вопроса для начала пробного урока.",
                      likes={"count": 3}, views={"count": 41}, comments={"count": 8})
        pages = {
            0: [
                post(1, "2024-11-01T09:00:00", "Старое закреплённое знакомство.", is_pinned=1),
                post(15, "2025-02-04T00:00:00", "Следующее касание."),
                lesson,
            ],
            3: [
                lesson,
                post(13, "2025-02-02T11:05:00", "Разбираем пример задания с учеником.",
                     likes={"count": 0}, comments={"count": 1},
                     attachments=[{"type": "photo"}]),
                post(12, "2025-02-01T00:00:00", "Как подготовить материалы к уроку.",
                     copy_history=[post(2, "2025-01-17T13:00:00", "Учебный чек-лист.")]),
            ],
            6: [
                post(11, "2025-01-31T23:59:59", "Пост до начала периода."),
                post(10, "2025-01-31T15:00:00", "Эскиз для разбора."),
                post(9, "2025-01-31T08:00:00", "Пример вводного задания."),
            ],
        }
        return {"count": 12, "items": pages[offset]}
    assert method == "wall.getComments"
    assert params["owner_id"] == -GROUP_ID and params["preview_length"] == 0
    post_id, root_id = params["post_id"], params.get("comment_id")
    if post_id == 14 and root_id == 101:
        replies = {
            0: [comment(105, "Подойдёт для группы.", reply_to_comment=101),
                comment(106, "А для индивидуального урока?", reply_to_comment=105),
                comment(107, "Начните с одного вопроса.", reply_to_comment=106)],
            3: [comment(108, "Уточню в начале занятия.", reply_to_comment=101)],
        }
        return {"count": 8, "current_level_count": 4, "items": replies[offset]}
    if post_id == 14:
        comments = {
            0: [comment(101, "Какой вопрос лучше задать первым?", thread={"count": 4}),
                comment(102, "Сколько минут оставить на знакомство?"),
                comment(103, "Попробую завтра.")],
            3: [comment(104, "Можно ли использовать на пробном уроке для двух учеников?")],
        }
        return {"count": 8, "current_level_count": 4, "items": comments[offset]}
    if post_id == 13:
        return {"count": 1, "items": [comment(201, "Где взять печатный шаблон?")]}
    assert post_id == 12
    return {"count": 0, "items": []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="new demo output directory")
    args = parser.parse_args()
    sample = collect(VK(fixture), SOURCE, *period(FIRST, LAST), page_size=3, comment_limit=20, demo=True)
    export(args.output, sample)
    print(f"{args.output}: {len(sample[0])} synthetic posts, {len(sample[1])} synthetic comments")


if __name__ == "__main__":
    main()
