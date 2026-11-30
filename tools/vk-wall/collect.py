#!/usr/bin/env python3
"""Export VK posts by inclusive Moscow dates to local JSON Lines."""

import argparse
from collections import Counter
import datetime as dt
import json
from pathlib import Path
import shutil
import sys

from vk_local import API_VERSION, COUNTERS, VK, VKError, VKTransport, community_name, keychain_read

MOSCOW = dt.timezone(dt.timedelta(hours=3))


def period(first, last):
    try:
        start = dt.datetime.combine(dt.date.fromisoformat(first), dt.time.min, MOSCOW)
        end = dt.datetime.combine(dt.date.fromisoformat(last) + dt.timedelta(days=1),
                                  dt.time.min, MOSCOW)
        if start < end:
            return start, end
    except (ValueError, OverflowError):
        pass
    raise VKError("invalid_date_range")


def read_posts(client, community, start, end, page_size, page_limit):
    offset = 0
    seen = set()
    posts = []
    stats = dict(pages=0, raw_items=0, duplicates=0, excluded_nonpublic=0, missing_dates=0)
    last_date = None
    chronological = True
    oldest = newest = None
    failure = None
    stop = "wall_page_limit"
    for _ in range(page_limit):
        try:
            response = client.wall(community, page_size, offset)
        except VKError as error:
            if not stats["pages"]:
                raise
            stop, failure = "wall_read_error", error.as_dict()
            break
        stats["pages"] += 1
        stats["raw_items"] += response["raw_count"]
        stats["duplicates"] += response["duplicates"]
        stats["excluded_nonpublic"] += response["skipped"]
        stats["total_reported_last_page"] = response["total_reported"]
        older_page = False
        for item in response["items"]:
            key = (item["owner_id"], item["post_id"])
            if key in seen:
                stats["duplicates"] += 1
                continue
            seen.add(key)
            if item["date_utc"] is None:
                stats["missing_dates"] += 1
                chronological = False
                continue
            published = dt.datetime.fromisoformat(item["date_utc"])
            oldest = min(oldest, published) if oldest is not None else published
            newest = max(newest, published) if newest is not None else published
            if not item["is_pinned"]:
                if last_date is not None and published > last_date:
                    chronological = False
                last_date = published
                older_page = published < start
            if start <= published < end:
                posts.append(item)
        offset = response["next_offset"]
        if offset is None:
            stop = "wall_end"
            break
        if chronological and older_page:
            stop = "passed_start_date"
            break
    posts.sort(key=lambda item: (item["date_utc"], item["post_id"]), reverse=True)
    return posts, {
        **stats, "stop": stop, "next_offset": offset, "error": failure,
        "observed_reverse_chronological": chronological,
        "oldest_examined_utc": oldest.isoformat() if oldest is not None else None,
        "newest_examined_utc": newest.isoformat() if newest is not None else None,
    }


def read_comments(client, posts, page_size, request_limit):
    comments = []
    details = []
    requests = duplicates = 0

    def read_level(owner_id, post_id, root_id=None, expected=None):
        nonlocal requests, duplicates
        items = {}
        offset = 0
        total = None
        while requests < request_limit:
            requests += 1
            try:
                response = client.comments(owner_id, post_id, page_size, offset, root_id, expected)
            except VKError as error:
                return items, total, error.as_dict()
            total = response["total_reported"]
            duplicates += response["duplicates"]
            for item in response["items"]:
                comment_id = item["comment_id"]
                duplicates += comment_id in items
                items[comment_id] = item
            offset = response["next_offset"]
            if offset is None:
                reported = response["level_count"]
                if reported is not None and len(items) < reported:
                    return items, total, {"reason": "fewer_unique_comments_than_reported", "reported": reported}
                if not items and total > 0:
                    return items, total, {"reason": "no_items_with_nonzero_reported_total"}
                return items, total, None
        return items, total, {"reason": "comment_request_limit"}

    for post in posts:
        owner_id, post_id = post["owner_id"], post["post_id"]
        roots, total, error = read_level(owner_id, post_id)
        issues = [{"root_comment_id": None, **error}] if error else []
        replies = {}
        for root_id, root in roots.items():
            expected = root["thread_count"]
            if expected:
                batch, _, error = read_level(owner_id, post_id, root_id, expected)
                duplicates += len(batch.keys() & replies.keys())
                replies.update(batch)
                if error:
                    issues.append({"root_comment_id": root_id, **error})
        duplicates += len(replies.keys() & roots.keys())
        all_rows = roots | replies
        if not issues and total is not None and len(all_rows) < total:
            issues.append({"root_comment_id": None, "reason": "fewer_unique_comments_than_reported",
                           "reported": total})
        comments.extend(all_rows.values())
        details.append({
            "owner_id": owner_id, "post_id": post_id, "exported_rows": len(all_rows), "total_reported": total,
            "status": "partial" if all_rows and issues else "unavailable" if issues else "complete",
            "issues": issues,
        })
    return comments, {
        "status": "partial" if any(item["issues"] for item in details) else "complete",
        "requests": requests, "request_limit": request_limit, "duplicates": duplicates, "posts": details,
    }


def collect(client, source, start, end, page_size=100, page_limit=50, comment_limit=0, *, demo=False):
    started = dt.datetime.now(dt.timezone.utc)
    community = client.community(source)
    posts, wall = read_posts(client, community, start, end, page_size, page_limit)
    comments, comment_coverage = (
        read_comments(client, posts, page_size, comment_limit)
        if comment_limit else ([], {"status": "not_requested"})
    )
    wall_complete = (wall["stop"] in {"wall_end", "passed_start_date"}
                     and not wall["missing_dates"] and started >= end)
    coverage = {
        "format_version": 1, "source_type": "synthetic" if demo else "vk_api",
        "api_version": API_VERSION, "community": community,
        "period": {
            "from": start.date().isoformat(), "through": (end.date() - dt.timedelta(days=1)).isoformat(),
            "utc_offset": "+03:00", "elapsed_at_start": started >= end,
        },
        "started_at_utc": started.isoformat(),
        "finished_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "status": "complete" if wall_complete and comment_coverage["status"] != "partial" else "partial",
        "wall": {
            **wall, "status": "complete" if wall_complete else "partial", "filter": "owner",
            "page_size": page_size, "page_limit": page_limit,
            "exported_posts": len(posts),
            "oldest_exported_utc": posts[-1]["date_utc"] if posts else None,
            "newest_exported_utc": posts[0]["date_utc"] if posts else None,
            "available_counters": {name: 0 for name in COUNTERS}
                                  | dict(Counter(name for post in posts for name in post["counters"])),
        },
        "comments": {**comment_coverage, "exported_rows": len(comments)},
    }
    return posts, comments, coverage


def export(path, bundle):
    posts, comments, coverage = bundle
    path.parent.mkdir(parents=True, exist_ok=True)
    path.mkdir(mode=0o700)
    try:
        datasets = {"posts.jsonl": posts}
        if coverage["comments"]["status"] != "not_requested":
            datasets["comments.jsonl"] = comments
        for name, rows in datasets.items():
            with (path / name).open("x", encoding="utf-8", newline="\n") as stream:
                for row in rows:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        with (path / "coverage.json").open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(coverage, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    except (OSError, KeyboardInterrupt):
        shutil.rmtree(path, ignore_errors=True)
        raise


def positive(text):
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("community", help="URL, short name or ID of an open VK community")
    parser.add_argument("--from", dest="first", required=True, metavar="YYYY-MM-DD")
    parser.add_argument("--to", dest="last", required=True, metavar="YYYY-MM-DD")
    parser.add_argument("--output", required=True, type=Path, help="new local export directory")
    parser.add_argument("--comments", action="store_true", help="export comments and replies")
    parser.add_argument("--page-size", type=positive, default=100)
    parser.add_argument("--max-wall-pages", type=positive, default=50)
    parser.add_argument("--max-comment-requests", type=positive, default=300)
    args = parser.parse_args()
    try:
        if args.page_size > 100:
            raise VKError("invalid_page_size")
        start, end = period(args.first, args.last)
        community_name(args.community)
        output = args.output.expanduser()
        if output.exists() or output.is_symlink():
            raise VKError("output_already_exists")
        client = VK(VKTransport(keychain_read()))
        bundle = collect(client, args.community, start, end, args.page_size, args.max_wall_pages,
                         args.max_comment_requests if args.comments else 0)
        export(output, bundle)
    except VKError as error:
        print(json.dumps(error.as_dict()), file=sys.stderr)
        return 2
    except FileExistsError:
        print('{"reason": "output_already_exists"}', file=sys.stderr)
        return 2
    except OSError:
        print('{"reason": "export_write_failed"}', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print('{"reason": "interrupted"}', file=sys.stderr)
        return 2
    coverage = bundle[2]
    print(json.dumps({
        "status": coverage["status"], "posts": coverage["wall"]["exported_posts"],
        "comments": coverage["comments"]["exported_rows"], "output": str(output),
    }, ensure_ascii=False))
    return 0 if coverage["status"] == "complete" else 3


if __name__ == "__main__":
    sys.exit(main())
