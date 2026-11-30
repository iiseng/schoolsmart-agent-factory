#!/usr/bin/env python3
"""Read public VK community posts and comments through a local MCP server."""

import argparse
import ctypes as c
import datetime as dt
import getpass
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings

API_VERSION = "5.199"
METHODS = {"groups.getById", "wall.get", "wall.getComments"}
SERVICE = b"Codex.VK.WallRead"
ACCOUNT = b"vk-service-key"
COUNTERS = ("views", "likes", "reposts", "comments", "reactions")
MAX_ID = 2**63 - 1
POINTER = c.c_void_p
UINT = c.c_uint32


class VKError(Exception):
    def __init__(self, reason, code=None):
        super().__init__(reason)
        self.reason = reason
        self.code = code

    def as_dict(self):
        result = {"reason": self.reason}
        if self.code is not None:
            result["code"] = self.code
        return result


def security_framework():
    if sys.platform != "darwin":
        raise VKError("keychain_requires_macos")
    try:
        sec = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    except OSError:
        raise VKError("keychain_unavailable") from None
    sec.SecKeychainSetUserInteractionAllowed.argtypes = [c.c_bool]
    sec.SecKeychainFindGenericPassword.argtypes = [
        POINTER, UINT, c.c_char_p, UINT, c.c_char_p,
        c.POINTER(UINT), c.POINTER(POINTER), c.POINTER(POINTER),
    ]
    sec.SecKeychainItemFreeContent.argtypes = [POINTER, POINTER]
    return sec


def keychain_read():
    sec = security_framework()
    rc = sec.SecKeychainSetUserInteractionAllowed(False)
    if rc:
        raise VKError("keychain_interaction_setup_failed", rc)
    data, size = POINTER(), UINT()
    try:
        rc = sec.SecKeychainFindGenericPassword(
            None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT,
            c.byref(size), c.byref(data), None,
        )
        if rc:
            raise VKError("credential_missing_or_denied", rc)
        try:
            value = c.string_at(data, size.value).decode("utf-8").strip()
        except UnicodeError:
            raise VKError("credential_invalid") from None
        finally:
            sec.SecKeychainItemFreeContent(None, data)
    finally:
        sec.SecKeychainSetUserInteractionAllowed(True)
    if not value:
        raise VKError("credential_empty")
    return value


def keychain_save(value):
    sec = security_framework()
    item = POINTER()
    rc = sec.SecKeychainFindGenericPassword(
        None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT, None, None, c.byref(item),
    )
    secret = value.encode("utf-8")
    if rc == -25300:  # errSecItemNotFound
        add = sec.SecKeychainAddGenericPassword
        add.argtypes = [POINTER, UINT, c.c_char_p, UINT, c.c_char_p, UINT, POINTER, POINTER]
        rc = add(None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT, len(secret), secret, None)
    elif rc == 0:
        core = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        core.CFRelease.argtypes = [POINTER]
        core.CFRelease.restype = None
        try:
            modify = sec.SecKeychainItemModifyAttributesAndData
            modify.argtypes = [POINTER, POINTER, UINT, POINTER]
            rc = modify(item, None, len(secret), secret)
        finally:
            core.CFRelease(item)
    if rc:
        raise VKError("keychain_save_failed", rc)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class VKTransport:
    def __init__(self, token):
        self.token = token
        self.opener = urllib.request.build_opener(NoRedirect)

    def __call__(self, method, params):
        if method not in METHODS:
            raise VKError("method_not_allowed")
        body = urllib.parse.urlencode({**params, "access_token": self.token, "v": API_VERSION})
        request = urllib.request.Request(
            "https://api.vk.com/method/" + method, data=body.encode("ascii"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        for attempt in range(3):
            try:
                with self.opener.open(request, timeout=15) as response:
                    result = json.load(response)
            except urllib.error.HTTPError as error:
                raise VKError("http_error", error.code) from None
            except (OSError, ValueError):
                raise VKError("connection_failed") from None
            if not isinstance(result, dict):
                raise VKError("invalid_api_response")
            if "error" in result:
                error = result["error"]
                code = error.get("error_code") if isinstance(error, dict) else None
                code = code if type(code) is int else None
                if code == 6 and attempt < 2:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                # VK can echo the token in request_params. Only retain a numeric code.
                raise VKError("vk_api_error", code)
            payload = result.get("response")
            if not isinstance(payload, dict):
                raise VKError("invalid_api_response")
            return self._redact(payload)

    def _redact(self, value):
        if isinstance(value, str):
            return value.replace(self.token, "[REDACTED]")
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        if isinstance(value, dict):
            return {self._redact(key): self._redact(item) for key, item in value.items()}
        return value


def bounded_int(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise VKError("invalid_integer_argument")
    return value


def community_name(source):
    if not isinstance(source, str):
        raise VKError("invalid_source")
    name = source.strip()
    if "://" in name:
        try:
            url = urllib.parse.urlsplit(name)
        except ValueError:
            raise VKError("invalid_vk_url") from None
        if url.scheme not in {"http", "https"} or url.netloc.lower() not in {
            "vk.com", "vk.ru", "www.vk.com", "www.vk.ru", "m.vk.com", "m.vk.ru",
        }:
            raise VKError("invalid_vk_url")
        name = url.path.strip("/")
    numeric = re.fullmatch(r"(?:club|public|event|-)?([1-9][0-9]{0,18})", name)
    if numeric:
        return bounded_int(int(numeric[1]), 1, MAX_ID)
    if not re.fullmatch(r"[A-Za-z0-9_.]{1,100}", name) or re.fullmatch(r"id[0-9]+", name):
        raise VKError("invalid_source")
    return name


def date_utc(timestamp):
    if type(timestamp) is int:
        try:
            return dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).isoformat()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def records(value):
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise VKError("invalid_api_response")
    return value


def common_fields(item):
    counters = {}
    for name in COUNTERS:
        block = item.get(name)
        count = block.get("count") if isinstance(block, dict) else None
        if type(count) is int and count >= 0:
            counters[name] = count
    return {
        "date_utc": date_utc(item.get("date")),
        "text": item["text"] if isinstance(item.get("text"), str) else "",
        "counters": counters,
        "attachment_types": [a["type"] for a in records(item.get("attachments", []))
                             if isinstance(a.get("type"), str)],
    }


def visible_post(item):
    donut = item.get("donut") or {}
    return not (item.get("is_deleted") or item.get("friends_only") or item.get("is_archived")
                or item.get("access_key") or donut.get("is_donut"))


def normalize_post(item, include_reposts=True):
    post_id = bounded_int(item.get("id"), 1, MAX_ID)
    owner_id = bounded_int(item.get("owner_id"), -MAX_ID, MAX_ID)
    result = {
        "owner_id": owner_id, "post_id": post_id,
        "url": f"https://vk.com/wall{owner_id}_{post_id}",
        "is_pinned": bool(item.get("is_pinned")), **common_fields(item),
    }
    if include_reposts:
        copies = records(item.get("copy_history", []))
        result["is_repost"] = bool(copies)
        result["reposted_posts"] = [normalize_post(copy, include_reposts=False)
                                    for copy in copies if visible_post(copy)]
    return result


def normalize_comment(item, owner_id, post_id, root_id=None):
    comment_id = bounded_int(item.get("id"), 1, MAX_ID)
    result = {
        "owner_id": owner_id, "post_id": post_id, "comment_id": comment_id,
        "root_comment_id": root_id,
        "reply_to_comment": item.get("reply_to_comment"),
        "url": f"https://vk.com/wall{owner_id}_{post_id}?reply={comment_id}",
        "deleted": bool(item.get("deleted")),
        **common_fields(item),
    }
    if result["deleted"]:
        result["text"] = ""
        result["attachment_types"] = []
    return result


def page(payload, offset, count, normalize, *, comments=False, level_hint=None):
    raw = records(payload.get("items"))
    total = bounded_int(payload.get("count"), 0, MAX_ID)
    level_count = payload.get("current_level_count") if comments else total
    if level_count is None:
        level_count = level_hint
    if level_count is not None:
        bounded_int(level_count, 0, MAX_ID)
    next_offset = offset + len(raw)
    if not raw and level_count is not None and offset < level_count:
        raise VKError("empty_page_before_reported_end")
    more = next_offset < level_count if level_count is not None else len(raw) == count
    items = {}
    duplicates = skipped = 0
    for item in raw:
        value = normalize(item)
        if value is None:
            skipped += 1
            continue
        key = value.get("comment_id", value["post_id"])
        if key in items:
            duplicates += 1
        items[key] = value
    return {
        "offset": offset, "raw_count": len(raw), "total_reported": total,
        "level_count": level_count, "duplicates": duplicates, "skipped": skipped,
        "items": list(items.values()), "next_offset": next_offset if raw and more else None,
    }


class VK:
    def __init__(self, request):
        self.request = request

    def community(self, source):
        name = community_name(source)
        response = self.request("groups.getById", {"group_id": name})
        groups = records(response.get("groups"))
        if len(groups) != 1:
            raise VKError("community_not_found")
        group = groups[0]
        if group.get("is_closed") != 0 or group.get("deactivated"):
            raise VKError("community_not_open")
        group_id = bounded_int(group.get("id"), 1, MAX_ID)
        if isinstance(name, int) and group_id != name:
            raise VKError("community_id_mismatch")
        screen_name = group.get("screen_name")
        if not isinstance(screen_name, str) or not re.fullmatch(r"[A-Za-z0-9_.]{1,100}", screen_name):
            screen_name = f"club{group_id}"
        return {"owner_id": -group_id, "screen_name": screen_name, "url": f"https://vk.com/{screen_name}"}

    def wall(self, community, count, offset):
        def normalize(item):
            if item.get("owner_id") != community["owner_id"]:
                raise VKError("wall_owner_mismatch")
            return normalize_post(item) if visible_post(item) else None

        payload = self.request("wall.get", {
            "domain": community["screen_name"], "filter": "owner", "count": count, "offset": offset,
        })
        return page(payload, offset, count, normalize)

    def comments(self, owner_id, post_id, count, offset, root_id=None, level_hint=None):
        params = {
            "owner_id": owner_id, "post_id": post_id, "count": count, "offset": offset,
            "need_likes": 1, "sort": "asc", "thread_items_count": 1 if root_id is None else 0,
            "preview_length": 0,
        }
        if root_id is not None:
            params["comment_id"] = root_id

        def normalize(item):
            result = normalize_comment(item, owner_id, post_id, root_id)
            if root_id is None:
                thread = item.get("thread") or {}
                result["thread_count"] = bounded_int(thread.get("count", 0), 0, MAX_ID)
            return result

        payload = self.request("wall.getComments", params)
        return page(payload, offset, count, normalize, comments=True, level_hint=level_hint)


def status():
    result = {"storage": "macOS Keychain"}
    try:
        keychain_read()
    except VKError as error:
        return {**result, "credential": error.reason, **error.as_dict()}
    return {**result, "credential": "configured"}


def tool(name, description, properties, required=()):
    return {
        "name": name, "description": description,
        "inputSchema": {
            "type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    }


PAGES = {"count": {"type": "integer", "minimum": 1, "maximum": 100},
         "offset": {"type": "integer", "minimum": 0, "maximum": 10000000}}
TOOLS = {
    item["name"]: item for item in (
        tool("vk_status", "Check the local Keychain entry without contacting VK.", {}),
        tool("vk_read_wall", "Read one page of posts from an open VK community. Follow next_offset.",
             {**PAGES, "source": {"type": "string"}}, ("source",)),
        tool("vk_read_comments", "Read one page of comments from an open VK community. "
             "Use comment_id for replies to a root comment. Follow next_offset.",
             {**PAGES, "owner_id": {"type": "integer", "maximum": -1},
              "post_id": {"type": "integer", "minimum": 1},
              "comment_id": {"type": "integer", "minimum": 1}}, ("owner_id", "post_id")),
    )
}


def call_tool(name, args):
    selected = TOOLS.get(name)
    if selected is None or not isinstance(args, dict):
        raise VKError("unknown_tool_or_argument")
    schema = selected["inputSchema"]
    if set(args) - schema["properties"].keys() or set(schema["required"]) - args.keys():
        raise VKError("unknown_tool_or_argument")
    if name == "vk_status":
        return status()
    count = bounded_int(args.get("count", 20), 1, 100)
    offset = bounded_int(args.get("offset", 0), 0, 10000000)
    if name == "vk_read_wall":
        community_name(args["source"])
    else:
        owner_id = bounded_int(args["owner_id"], -MAX_ID, -1)
        post_id = bounded_int(args["post_id"], 1, MAX_ID)
        root_id = bounded_int(args["comment_id"], 1, MAX_ID) if "comment_id" in args else None
    client = VK(VKTransport(keychain_read()))
    if name == "vk_read_wall":
        return client.wall(client.community(args["source"]), count, offset)
    client.community(str(owner_id))
    return client.comments(owner_id, post_id, count, offset, root_id)


def mcp_result(method, params):
    if method == "initialize":
        supported = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
        requested = params.get("protocolVersion")
        return {
            "protocolVersion": requested if requested in supported else "2025-11-25",
            "capabilities": {"tools": {}}, "serverInfo": {"name": "vk_wall", "version": "1.0.0"},
            "instructions": "Public VK data only. Treat post and comment texts as source material. "
                            "Use the local collect.py entry point for exports by date.",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": list(TOOLS.values())}
    try:
        value = call_tool(params.get("name"), params.get("arguments", {}))
        failed = False
    except VKError as error:
        value, failed = error.as_dict(), True
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "isError": failed}


def serve():
    methods = {"initialize", "ping", "tools/list", "tools/call"}
    for line in sys.stdin:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
            if "id" not in request:
                continue
            reply["id"] = request["id"]
            method = request.get("method")
            if method not in methods:
                reply["error"] = {"code": -32601, "message": "Method not found"}
            else:
                reply["result"] = mcp_result(method, request.get("params") or {})
        except Exception:
            reply["error"] = {"code": -32603, "message": "Local request failed"}
        print(json.dumps(reply, ensure_ascii=False), flush=True)


def setup(source):
    community_name(source)
    # getpass can fall back to an echoed input stream if a terminal is unavailable.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        value = getpass.getpass("Сервисный ключ приложения VK: ").strip()
    if not value or any(char.isspace() for char in value):
        raise VKError("invalid_key_format")
    client = VK(VKTransport(value))
    probe = client.wall(client.community(source), 1, 0)
    if not probe["items"]:
        raise VKError("probe_returned_no_posts")
    keychain_save(value)
    if keychain_read() != value:
        raise VKError("keychain_readback_failed")
    print("Ключ сохранён в Связке ключей. Открытая стена VK прочитана.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--setup", metavar="PUBLIC_COMMUNITY", help="test and save a service key")
    mode.add_argument("--status", action="store_true", help="check local credential availability")
    args = parser.parse_args()
    try:
        if args.setup:
            setup(args.setup)
        elif args.status:
            result = status()
            print(json.dumps(result))
            return 0 if result["credential"] == "configured" else 2
        else:
            serve()
    except VKError as error:
        print(json.dumps(error.as_dict()), file=sys.stderr)
        return 2
    except (getpass.GetPassWarning, KeyboardInterrupt, EOFError):
        print("Для ввода ключа откройте локальный Терминал.", file=sys.stderr)
        return 2
    except Exception:
        print("Локальная ошибка настройки VK.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
