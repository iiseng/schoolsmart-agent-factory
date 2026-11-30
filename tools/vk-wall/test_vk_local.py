import datetime as dt
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.parse

from collect import collect, export, period
from demo import FIRST, GROUP, GROUP_ID, LAST, SOURCE, fixture, post
import vk_local as vk


class VKTests(unittest.TestCase):
    def sample(self, **options):
        settings = {"page_size": 3, "comment_limit": 20, "demo": True, **options}
        return collect(vk.VK(fixture), SOURCE, *period(FIRST, LAST), **settings)

    def test_community_validation_and_closed_wall(self):
        self.assertEqual(vk.community_name("https://vk.ru/club123?from=menu"), 123)
        self.assertEqual(vk.community_name("-123"), 123)
        self.assertEqual(vk.community_name("https://m.vk.com/" + GROUP), GROUP)
        for invalid in ("https://outside.test/vk.ru", "https://vk.ru@outside.test/a", "id123",
                        "https://vk.com/a/b", "https://[", None):
            with self.subTest(invalid=invalid), self.assertRaises(vk.VKError):
                vk.community_name(invalid)
        request = Mock(return_value={"groups": [{"id": 123, "is_closed": 1}]})
        with self.assertRaisesRegex(vk.VKError, "community_not_open"):
            vk.VK(request).community("club123")
        request.assert_called_once_with("groups.getById", {"group_id": 123})

    def test_keychain_error_has_no_user_interaction(self):
        sec = Mock()
        sec.SecKeychainSetUserInteractionAllowed.return_value = 0
        sec.SecKeychainFindGenericPassword.return_value = -25300
        with patch.object(vk, "security_framework", return_value=sec):
            self.assertEqual(vk.status()["credential"], "credential_missing_or_denied")
        self.assertEqual(sec.SecKeychainFindGenericPassword.call_args.args[2:5],
                         (b"Codex.VK.WallRead", len(b"vk-service-key"), b"vk-service-key"))
        self.assertEqual([entry.args for entry in sec.SecKeychainSetUserInteractionAllowed.call_args_list],
                         [(False,), (True,)])

    def test_no_mutating_methods_or_credential_arguments(self):
        with patch.object(vk, "keychain_read") as load:
            for name, args in [("wall.post", {}), ("vk_read_wall", {"source": GROUP, "access_token": "secret"})]:
                with self.assertRaises(vk.VKError):
                    vk.call_tool(name, args)
            load.assert_not_called()
        with self.assertRaisesRegex(vk.VKError, "method_not_allowed"):
            vk.VKTransport("secret")("wall.post", {})

    def test_transport_keeps_token_in_body_and_sanitizes_response(self):
        transport = vk.VKTransport("secret-token")
        transport.opener = Mock()
        transport.opener.open.return_value = io.BytesIO(
            b'{"response":{"items":[{"text":"secret-token"}],"count":1}}')
        result = transport("wall.get", {"domain": GROUP})
        request = transport.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.vk.com/method/wall.get")
        self.assertEqual(urllib.parse.parse_qs(request.data.decode())["access_token"], ["secret-token"])
        self.assertNotIn("secret-token", json.dumps(result))
        self.assertIsNone(vk.NoRedirect().redirect_request(None, None, 302, "", {}, "https://outside.test"))

    def test_api_errors_and_retries(self):
        transport = vk.VKTransport("secret")
        transport.opener = Mock()
        transport.opener.open.side_effect = [
            io.BytesIO(b'{"error":{"error_code":6}}'),
            io.BytesIO(b'{"error":{"error_code":5,"error_msg":"secret","request_params":["secret"]}}'),
        ]
        with patch.object(vk.time, "sleep") as wait, self.assertRaises(vk.VKError) as error:
            transport("wall.get", {})
        wait.assert_called_once()
        self.assertEqual(error.exception.as_dict(), {"reason": "vk_api_error", "code": 5})

    def test_wall_pagination_period_and_cross_page_duplicate(self):
        posts, _, coverage = self.sample()
        self.assertEqual([item["post_id"] for item in posts], [14, 13, 12])
        self.assertEqual(posts[2]["date_utc"], "2025-01-31T21:00:00+00:00")
        self.assertEqual(posts[1]["counters"]["likes"], 0)
        self.assertNotIn("views", posts[1]["counters"])
        self.assertEqual(posts[2]["reposted_posts"][0]["text"], "Учебный чек-лист.")
        wall = coverage["wall"]
        self.assertEqual((wall["pages"], wall["raw_items"], wall["duplicates"]), (3, 9, 1))
        self.assertEqual(wall["stop"], "passed_start_date")
        self.assertEqual(wall["available_counters"]["views"], 1)
        self.assertEqual(coverage["status"], "complete")

    def test_wall_in_page_duplicates_use_raw_offset(self):
        item = post(2, "2025-02-03T13:00:00", "Учебный пост")
        request = Mock(return_value={"count": 3, "items": [item, item]})
        page = vk.VK(request).wall({"owner_id": -GROUP_ID, "screen_name": GROUP}, 2, 0)
        self.assertEqual((len(page["items"]), page["duplicates"], page["next_offset"]), (1, 1, 2))

    def test_disordered_wall_reads_past_date_boundary(self):
        def disordered(method, params):
            if method == "groups.getById":
                return fixture(method, params)
            pages = {
                0: [post(3, "2025-02-02T12:00:00", "А"), post(2, "2025-02-03T12:00:00", "Б"),
                    post(1, "2025-01-31T12:00:00", "В")],
                3: [post(4, "2025-02-01T12:00:00", "Г")],
            }
            return {"count": 4, "items": pages[params["offset"]]}

        posts, _, coverage = collect(vk.VK(disordered), SOURCE, *period(FIRST, LAST), page_size=3)
        self.assertFalse(coverage["wall"]["observed_reverse_chronological"])
        self.assertEqual(coverage["wall"]["stop"], "wall_end")
        self.assertEqual({item["post_id"] for item in posts}, {2, 3, 4})

    def test_comment_and_reply_pagination_and_optional_export(self):
        _, comments, coverage = self.sample()
        self.assertEqual(len(comments), 9)
        self.assertEqual(coverage["comments"]["requests"], 6)
        replies = [item for item in comments if item["root_comment_id"] == 101]
        self.assertEqual([item["comment_id"] for item in replies], [105, 106, 107, 108])
        self.assertEqual(replies[-1]["url"], f"https://vk.com/wall-{GROUP_ID}_14?reply=108")
        self.assertNotIn("author_id", replies[-1])
        _, comments, coverage = self.sample(comment_limit=0)
        self.assertEqual(comments, [])
        self.assertEqual(coverage["comments"]["status"], "not_requested")

    def test_comment_page_duplicates_never_report_full_coverage(self):
        def overlap(method, params):
            if method == "wall.getComments" and params["post_id"] == 14:
                item = {"id": 101, "text": "Дубль"}
                return {"count": 4, "current_level_count": 4,
                        "items": [item] * (1 if params["offset"] else 3)}
            return fixture(method, params)

        _, comments, coverage = collect(vk.VK(overlap), SOURCE, *period(FIRST, LAST),
                                        page_size=3, comment_limit=20)
        self.assertEqual(sum(item["comment_id"] == 101 for item in comments), 1)
        self.assertEqual(coverage["comments"]["duplicates"], 3)
        self.assertEqual(coverage["comments"]["posts"][0]["issues"][0]["reason"],
                         "fewer_unique_comments_than_reported")

    def test_partial_coverage_for_limits_and_api_error_after_first_page(self):
        _, _, coverage = self.sample(page_limit=1, comment_limit=1)
        self.assertEqual(coverage["wall"]["stop"], "wall_page_limit")
        self.assertEqual(coverage["comments"]["posts"][0]["issues"][0]["reason"], "comment_request_limit")
        self.assertEqual(coverage["status"], "partial")

        def interrupted(method, params):
            if method == "wall.get" and params["offset"] == 3:
                raise vk.VKError("connection_failed")
            return fixture(method, params)

        posts, _, coverage = collect(vk.VK(interrupted), SOURCE, *period(FIRST, LAST), page_size=3)
        self.assertEqual([item["post_id"] for item in posts], [14])
        self.assertEqual(coverage["wall"]["error"], {"reason": "connection_failed"})
        self.assertEqual(coverage["status"], "partial")

    def test_empty_page_before_reported_end_is_an_error(self):
        with self.assertRaisesRegex(vk.VKError, "empty_page_before_reported_end"):
            vk.page({"count": 8, "items": []}, 3, 3, lambda item: item)

    def test_future_period_is_partial(self):
        tomorrow = (dt.date.today() + dt.timedelta(days=2)).isoformat()

        def small_wall(method, params):
            if method == "wall.get":
                return {"count": 1, "items": [post(1, "2025-01-31T12:00:00", "Пост")] }
            return fixture(method, params)

        _, _, coverage = collect(vk.VK(small_wall), SOURCE, *period(FIRST, tomorrow), page_size=3)
        self.assertFalse(coverage["period"]["elapsed_at_start"])
        self.assertEqual(coverage["status"], "partial")

    def test_local_export_and_no_overwrite(self):
        bundle = self.sample()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "extract"
            export(target, bundle)
            with self.assertRaises(FileExistsError):
                export(target, bundle)
            coverage = json.loads((target / "coverage.json").read_text(encoding="utf-8"))
            self.assertEqual(coverage["source_type"], "synthetic")
            for name, expected in {"posts": 3, "comments": 9}.items():
                rows = (target / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(rows), expected)
                self.assertTrue(all(json.loads(row)["text"] for row in rows))

    def test_mcp_stdio(self):
        requests = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "wall.post"}},
            {"id": 4, "method": "tools/call", "params": {"name": "vk_status"}},
        ]
        run = subprocess.run(
            [sys.executable, "-IB", str(Path(vk.__file__))],
            input="".join(json.dumps({"jsonrpc": "2.0", **request}) + "\n" for request in requests),
            text=True, capture_output=True, check=True, timeout=10,
        )
        init, tools, error, status = [json.loads(line)["result"] for line in run.stdout.splitlines()]
        self.assertEqual(init["protocolVersion"], "2025-11-25")
        self.assertEqual({tool["name"] for tool in tools["tools"]}, vk.TOOLS.keys())
        self.assertTrue(error["isError"])
        self.assertIn("credential", json.loads(status["content"][0]["text"]))
        self.assertEqual(run.stderr, "")


if __name__ == "__main__":
    unittest.main()
