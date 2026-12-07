import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from daphne import bot as bot_module
from daphne.bot import (
    _upload_resolved_video,
    extract_video_url,
    help_command,
    start_command,
    log_update,
    log_handler,
)
from daphne.config import (
    load_config,
    max_concurrent_downloads,
    max_user_concurrent_downloads,
)
from daphne.messages import PARSE_MODE_HTML
from daphne.rbac import RbacService, get_rbac_config_path
from daphne.video import Video
from matcha import Card, MediaInfo, Policy, Reason, StreamPlan

BILI = "https://www.bilibili.com/video/BV1abc"


def _video(size=None, *, title="Video", uploader="Uploader", duration=90, url=BILI):
    """A resolved video, the shape `_upload_resolved_video` now receives."""
    plan = (
        None
        if size is None
        else StreamPlan(
            video=None,
            audio=None,
            estimated_bytes=size,
            quality="480p",
            needs_merge=False,
        )
    )
    info = MediaInfo(
        platform="bilibili",
        kind="video",
        work_id="BV1abc",
        title=title,
        creator=uploader,
        duration_s=duration,
        canonical_url=url,
    )
    return Video(ref=None, canonical_url=url, info=info, plan=plan)


class TestRbac(unittest.TestCase):
    def setUp(self):
        self.config_data = {
            "public_commands": ["help"],
            "roles": {
                "admin": {"permissions": ["*"]},
                "standard": {"permissions": ["convert_link"]},
            },
            "users": {"123456789": "admin", "12345": "standard"},
            "chats": {"-1002058191932": "standard"},
        }
        self.rbac = RbacService(self.config_data)

    def test_public_command(self):
        self.assertTrue(self.rbac.check_access(111, 222, "help").is_allowed())
        self.assertTrue(self.rbac.check_access(111, 222, "/help").is_allowed())

    def test_admin_bypass(self):
        self.assertTrue(
            self.rbac.check_access(123456789, 999, "convert_link").is_allowed()
        )

    def test_whitelist_enforcement(self):
        # Non-whitelisted user in non-whitelisted chat is denied
        self.assertTrue(self.rbac.check_access(999, 999, "convert_link").is_denied())
        # Whitelisted user in non-whitelisted chat is denied
        self.assertTrue(self.rbac.check_access(12345, 999, "convert_link").is_denied())
        # Non-whitelisted user in whitelisted chat requesting command not allowed by chat role is denied
        self.assertTrue(
            self.rbac.check_access(999, -1002058191932, "download_video").is_denied()
        )
        # Non-whitelisted user in whitelisted chat requesting command allowed by chat role is allowed (fallback)
        self.assertTrue(
            self.rbac.check_access(999, -1002058191932, "convert_link").is_allowed()
        )

    def test_intersection_logic(self):
        self.assertTrue(
            self.rbac.check_access(12345, -1002058191932, "convert_link").is_allowed()
        )

    def test_missing_rbac_toml_fallback(self):
        with patch("os.path.exists", return_value=False):
            svc = RbacService.load("non_existent_file.toml")
            self.assertTrue(svc.check_access(111, 222, "help").is_allowed())
            self.assertTrue(svc.check_access(111, 222, "convert_link").is_denied())


class TestPathsAndXDG(unittest.TestCase):
    def tearDown(self):
        load_config.cache_clear()

    def test_rbac_cwd_fallback(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch("os.path.exists", lambda path: path == "rbac.toml"):
                self.assertEqual(get_rbac_config_path(), "rbac.toml")

    def test_rbac_xdg_fallback(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch("os.path.exists", return_value=False):
                self.assertEqual(
                    get_rbac_config_path(),
                    os.path.expanduser("~/.config/daphne/rbac.toml"),
                )


class TestApplicationBuilder(unittest.TestCase):
    def test_build_dispatcher_registers_all_update_paths(self):
        dispatcher = bot_module.build_dispatcher()

        self.assertEqual(len(dispatcher.sub_routers), 1)
        router = dispatcher.sub_routers[0]
        self.assertEqual(len(router.message.handlers), 3)
        self.assertEqual(len(router.callback_query.handlers), 1)


class TestLogUpdate(unittest.IsolatedAsyncioTestCase):
    async def test_logs_message_updates(self):
        update = MagicMock()
        update.update_id = 42
        update.effective_user.id = 111
        update.effective_chat.id = -100
        update.message.text = "/grant standard_group"
        update.callback_query = None
        update.inline_query = None

        with self.assertLogs("daphne.bot", level="INFO") as cm:
            await log_update(update, MagicMock())

        self.assertTrue(
            any(
                "update_id=42" in line and "/grant standard_group" in line
                for line in cm.output
            )
        )

    async def test_does_not_log_plain_text_prose(self):
        update = MagicMock()
        update.update_id = 44
        update.effective_user.id = 111
        update.effective_chat.id = -100
        update.message.text = "private chat message secret text"
        update.callback_query = None
        update.inline_query = None

        with self.assertLogs("daphne.bot", level="INFO") as cm:
            await log_update(update, MagicMock())

        self.assertTrue(
            all("private chat message secret text" not in line for line in cm.output)
        )

    async def test_logs_callback_query_updates(self):
        update = MagicMock()
        update.update_id = 43
        update.effective_user.id = 111
        update.effective_chat.id = -100
        update.message = None
        update.callback_query.data = "dl:abc123"
        update.inline_query = None

        with self.assertLogs("daphne.bot", level="INFO") as cm:
            await log_update(update, MagicMock())

        self.assertTrue(any("dl:abc123" in line for line in cm.output))


class TestLogHandler(unittest.IsolatedAsyncioTestCase):
    def _update(self):
        update = MagicMock()
        update.effective_user.id = 111
        update.effective_chat.id = -100
        return update

    async def test_logs_start_and_end_on_success(self):
        async def inner(update, context):
            return "ok"

        wrapped = log_handler("my_handler")(inner)
        with self.assertLogs("daphne.bot", level="INFO") as cm:
            result = await wrapped(self._update(), MagicMock())

        self.assertEqual(result, "ok")
        joined = "\n".join(cm.output)
        self.assertIn("Handler start: name=my_handler", joined)
        self.assertIn("Handler end: name=my_handler", joined)

    async def test_logs_failure_and_reraises(self):
        async def inner(update, context):
            raise ValueError("boom")

        wrapped = log_handler("my_handler")(inner)
        with self.assertLogs("daphne.bot", level="INFO") as cm:
            with self.assertRaises(ValueError):
                await wrapped(self._update(), MagicMock())

        joined = "\n".join(cm.output)
        self.assertIn("Handler start: name=my_handler", joined)
        self.assertIn("Handler failed: name=my_handler", joined)


class TestBotCommands(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.update = MagicMock()
        self.update.effective_user.id = 123456789
        self.update.effective_user.username = "haru"
        self.update.effective_user.full_name = "Haru"
        self.update.effective_chat.id = -1002058191932
        self.update.message.reply_text = AsyncMock()
        self.context = MagicMock()

    async def test_help_command(self):
        await help_command(self.update, self.context)
        self.update.message.reply_text.assert_called_once()
        text = self.update.message.reply_text.call_args[0][0]
        self.assertIn("Twitter/X", text)
        self.assertEqual(
            self.update.message.reply_text.call_args[1]["parse_mode"], PARSE_MODE_HTML
        )

    async def test_start_command_responds(self):
        await start_command(self.update, self.context)
        self.update.message.reply_text.assert_called_once()
        text = self.update.message.reply_text.call_args[0][0]
        self.assertIn("Welcome", text)
        self.assertIn("Twitter/X", text)
        # The overview has no raw placeholders that Telegram would parse as HTML tags.
        self.assertNotIn("<link>", text)

    @patch("daphne.bot.check_access_and_reply", return_value=False)
    async def test_start_command_enforces_rbac(self, mock_check):
        await start_command(self.update, self.context)
        mock_check.assert_called_once_with(self.update, "help")
        self.update.message.reply_text.assert_not_called()


class TestVideoHandler(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.update = MagicMock()
        self.update.effective_user.username = "haru"
        self.update.effective_user.full_name = "Haru"
        self.update.effective_chat.id = -1002058191932
        self.update.message.reply_text = AsyncMock()
        self.update.message.delete = AsyncMock()
        self.update.message.reply_to_message = None
        self.update.message.is_topic_message = False
        self.status = MagicMock()
        self.status.delete = AsyncMock()
        self.status.edit_text = AsyncMock()
        self.update.message.reply_text.return_value = self.status
        self.context = MagicMock()
        self.context.bot.send_video = AsyncMock()

    def test_extract_video_url_sanitizes_bilibili(self):
        self.assertEqual(
            extract_video_url(
                "https://www.bilibili.com/video/BV1abc/?share_source=copy_web&p=1"
            ),
            "https://www.bilibili.com/video/BV1abc",
        )
        self.assertEqual(
            extract_video_url("bilibili.com/video/BV1abc/?share_source=copy_web&p=1"),
            "https://www.bilibili.com/video/BV1abc",
        )

    def test_extract_instagram_and_tiktok_links(self):
        from daphne.instagram import contains_instagram_link, extract_instagram_link
        from daphne.tiktok import contains_tiktok_link, extract_tiktok_link

        # Instagram
        self.assertTrue(
            contains_instagram_link(
                "Check this: https://www.instagram.com/p/DXS4QzZAqxB/?hl=en"
            )
        )
        self.assertEqual(
            extract_instagram_link(
                "Check this: https://www.instagram.com/p/DXS4QzZAqxB/?hl=en"
            ),
            "https://www.instagram.com/p/DXS4QzZAqxB",
        )

        # TikTok
        self.assertTrue(
            contains_tiktok_link("Check this: https://www.tiktok.com/@user/video/12345")
        )
        self.assertEqual(
            extract_tiktok_link("Check this: https://www.tiktok.com/@user/video/12345"),
            "https://www.tiktok.com/@user/video/12345",
        )

    @patch("daphne.config.video_upload_limit_mb", return_value=512)
    @patch("daphne.bot.download_video", return_value="/tmp/video.mp4")
    @patch("os.path.getsize", return_value=513 * 1024 * 1024)
    async def test__upload_resolved_video_cards_the_real_bytes_after_download(
        self, mock_getsize, mock_download, mock_limit
    ):
        # The upload-or-card decision already happened before this ran, so the only size
        # check left is the real file: a download that grew past the limit still cards.
        await _upload_resolved_video(
            self.update,
            self.context,
            _video(size=10 * 1024 * 1024, title="Huge Video", duration=120),
        )

        mock_download.assert_called_once()
        self.context.bot.send_video.assert_not_called()
        self.assertEqual(self.update.message.reply_text.call_count, 2)
        text = self.update.message.reply_text.call_args_list[-1][0][0]
        kwargs = self.update.message.reply_text.call_args_list[-1][1]
        self.assertIn("Video is over 512 MB", text)
        self.assertIn("Huge Video", text)
        button_download = kwargs["reply_markup"].inline_keyboard[0][0]
        button_source = kwargs["reply_markup"].inline_keyboard[0][1]
        self.assertEqual(button_download.text, "Download video")
        self.assertTrue(button_download.callback_data.startswith("dl:"))
        self.assertEqual(button_source.text, "Open source")
        self.assertEqual(button_source.url, "https://www.bilibili.com/video/BV1abc")
        self.update.message.delete.assert_not_called()

    @patch("daphne.config.video_upload_limit_mb", return_value=512)
    @patch("daphne.bot.probe_video_dimensions", return_value=(1920, 1080, 90))
    @patch("daphne.bot.download_video", return_value="/tmp/video.mp4")
    @patch("os.path.getsize", return_value=1024 * 1024)
    async def test__upload_resolved_video_unknown_size_downloads_and_sends_video(
        self, mock_getsize, mock_download, mock_probe, mock_limit
    ):
        with patch("builtins.open", unittest.mock.mock_open()):
            await _upload_resolved_video(
                self.update, self.context, _video(title="Unknown Size Video")
            )

        mock_download.assert_called_once()
        self.context.bot.send_video.assert_called_once()
        kwargs = self.context.bot.send_video.call_args[1]
        self.assertEqual(kwargs["width"], 1920)
        self.assertEqual(kwargs["height"], 1080)
        self.assertEqual(kwargs["duration"], 90)
        self.update.message.delete.assert_called_once()

    @patch("daphne.config.video_upload_limit_mb", return_value=512)
    @patch(
        "daphne.bot.download_video",
        side_effect=RuntimeError(
            "failed https://api.telegram.org/bot123456:ABCDEF1234567890abcdef/getMe?token=secret123"
        ),
    )
    async def test__upload_resolved_video_redacts_exception_text(
        self, mock_download, mock_limit
    ):
        await _upload_resolved_video(self.update, self.context, _video())
        edited_text = self.status.edit_text.call_args_list[-1][0][0]
        self.assertIn("Video download failed:", edited_text)
        self.assertNotIn("ABCDEF1234567890abcdef", edited_text)
        self.assertNotIn("secret123", edited_text)

    @patch("daphne.bot.rbac_service")
    @patch("daphne.config.video_upload_limit_mb", return_value=512)
    @patch("daphne.bot._upload_resolved_video", autospec=True)
    @patch("daphne.bot.resolve_or_blank")
    async def test_handle_video_url_resolves_then_takes_the_upload_path(
        self, mock_resolve, mock_handle_video, mock_limit, mock_rbac
    ):
        mock_access = MagicMock()
        mock_access.is_allowed.return_value = True
        mock_rbac.check_access.return_value = mock_access
        # The seam TikTok and Instagram reach after their own extractor failed. A
        # priced link rides the gate to an upload; an unpriced one would card.
        resolved = _video(size=10 * 1024 * 1024, title="Resolved")
        mock_resolve.return_value = resolved

        await bot_module.handle_video_url(
            self.update, self.context, BILI, platform="tiktok"
        )

        mock_resolve.assert_called_once_with(BILI, platform="tiktok")
        mock_handle_video.assert_awaited_once_with(self.update, self.context, resolved)

    @patch("daphne.video.POLICY", Policy(auto_preview=None))
    @patch("daphne.bot.rbac_service")
    @patch("daphne.config.video_upload_limit_mb", return_value=512)
    async def test_decide_delivery_cards_when_the_policy_makes_no_choice(
        self, mock_limit, mock_rbac
    ):
        # matcha v0.3.0 refuses a policy that made no `auto_preview` choice, raising
        # PolicyError (a MatchaError) instead of reporting a product decision daphne
        # never made. It must be caught at the gate, never escape as an exception.
        mock_access = MagicMock()
        mock_access.is_allowed.return_value = True
        mock_rbac.check_access.return_value = mock_access

        decision = await bot_module.decide_delivery(
            self.update, _video(size=1024), "Haru"
        )

        self.assertIsInstance(decision, Card)
        self.assertIs(decision.reason, Reason.NO_PLAN)
        self.context.bot.send_video.assert_not_called()
        # The card claims nothing it did not measure: no size, but a working source.
        text = self.update.message.reply_text.call_args[0][0]
        self.assertIn("Video Details", text)
        self.assertNotIn("over", text)

    def test_preprocess_text_links(self):
        from daphne.bot import preprocess_text_links

        # Without scheme
        self.assertEqual(
            preprocess_text_links("bilibili.com/video/BV1tEEz6uELi"),
            "https://bilibili.com/video/BV1tEEz6uELi",
        )
        # With scheme (http)
        self.assertEqual(
            preprocess_text_links("http://youtube.com/watch?v=123"),
            "http://youtube.com/watch?v=123",
        )
        # With scheme (https)
        self.assertEqual(
            preprocess_text_links("https://x.com/user/status/123"),
            "https://x.com/user/status/123",
        )
        # Multiple links and normal text
        self.assertEqual(
            preprocess_text_links(
                "Cool video at bilibili.com/video/BV1tEEz6uELi and youtube.com/watch?v=123"
            ),
            "Cool video at https://bilibili.com/video/BV1tEEz6uELi and https://youtube.com/watch?v=123",
        )
        # Email address (should not match because of lookbehind)
        self.assertEqual(
            preprocess_text_links("contact uploader@bilibili.com"),
            "contact uploader@bilibili.com",
        )


class TestMainInit(unittest.TestCase):
    @patch("os.path.exists", return_value=False)
    @patch("os.makedirs")
    @patch("builtins.open")
    def test_run_init(self, mock_open, mock_makedirs, mock_exists):
        from daphne import main

        # Test global mode
        main.run_init(local=False)
        mock_makedirs.assert_called_with(
            os.path.expanduser("~/.config/daphne"), exist_ok=True
        )

        # Test local mode
        mock_makedirs.reset_mock()
        main.run_init(local=True)
        mock_makedirs.assert_called_with("./config", exist_ok=True)

        write_calls = [
            call
            for call in mock_open.call_args_list
            if (len(call.args) > 1 and "w" in call.args[1])
            or "w" in call.kwargs.get("mode", "")
        ]
        # 2 files written for local=False, 2 files written for local=True
        self.assertEqual(len(write_calls), 4)


class TestVideoPermissionsAndQuota(unittest.TestCase):
    def setUp(self):
        self.config_data = {
            "public_commands": ["help"],
            "help_limit": 2,
            "convert_link_limit": 2,
            "download_video_limit": 2,
            "preview_video_limit": 3,
            "roles": {
                "admin": {"permissions": ["*"]},
                "downloader_only": {"permissions": ["download_video"]},
                "preview_only": {"permissions": ["preview_video"]},
                "both": {
                    "permissions": [
                        "download_video",
                        "preview_video",
                        "convert_link",
                    ]
                },
            },
            "users": {
                "1": "admin",
                "2": "downloader_only",
                "3": "preview_only",
                "4": "both",
            },
            "chats": {
                "-1002058191932": "both",
                "-1001111111111": "downloader_only",
            },
        }
        self.rbac = RbacService(self.config_data)

    def test_quota_limits(self):
        # Admin is always allowed and does not consume quota
        for _ in range(5):
            self.assertTrue(
                self.rbac.check_access(1, -1002058191932, "download_video").is_allowed()
            )

        # User 2 (downloader_only): limit is 2
        self.assertTrue(
            self.rbac.check_access(2, -1002058191932, "download_video").is_allowed()
        )  # 1
        self.assertTrue(
            self.rbac.check_access(2, -1002058191932, "download_video").is_allowed()
        )  # 2
        self.assertTrue(
            self.rbac.check_access(
                2, -1002058191932, "download_video"
            ).is_rate_limited()
        )  # Exceeded

        # User 3 (preview_only): limit is 3
        self.assertTrue(
            self.rbac.check_access(3, -1002058191932, "preview_video").is_allowed()
        )  # 1
        self.assertTrue(
            self.rbac.check_access(3, -1002058191932, "preview_video").is_allowed()
        )  # 2
        self.assertTrue(
            self.rbac.check_access(3, -1002058191932, "preview_video").is_allowed()
        )  # 3
        self.assertTrue(
            self.rbac.check_access(3, -1002058191932, "preview_video").is_rate_limited()
        )  # Exceeded

        # User 4 (both): convert_link limit is 2
        self.assertTrue(
            self.rbac.check_access(4, -1002058191932, "convert_link").is_allowed()
        )  # 1
        self.assertTrue(
            self.rbac.check_access(4, -1002058191932, "convert_link").is_allowed()
        )  # 2
        self.assertTrue(
            self.rbac.check_access(4, -1002058191932, "convert_link").is_rate_limited()
        )  # Exceeded

        # Public command (help) hourly quota is 2
        # User 4 has limit 2 for help
        self.assertTrue(
            self.rbac.check_access(4, -1002058191932, "help").is_allowed()
        )  # 1
        self.assertTrue(
            self.rbac.check_access(4, -1002058191932, "help").is_allowed()
        )  # 2
        self.assertTrue(
            self.rbac.check_access(4, -1002058191932, "help").is_rate_limited()
        )  # Exceeded


class TestCallbackAndMessageHandler(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.update = MagicMock()
        self.update.effective_user.id = 12345
        self.update.effective_user.username = "haru"
        self.update.effective_user.full_name = "Haru"
        self.update.effective_chat.id = -1002058191932
        self.update.message.reply_text = AsyncMock()
        self.update.message.delete = AsyncMock()
        self.update.message.reply_to_message = None
        self.update.message.is_topic_message = False
        self.status = MagicMock()
        self.status.delete = AsyncMock()
        self.status.edit_text = AsyncMock()
        self.update.message.reply_text.return_value = self.status
        self.context = MagicMock()
        self.context.bot.send_video = AsyncMock()

    @patch("daphne.bot.rbac_service")
    @patch("daphne.bot.resolve_video")
    @patch("daphne.bot._upload_resolved_video")
    @patch("daphne.bot.send_video_card")
    async def test_media_message_handler_preview_path(
        self, mock_send_card, mock_handle_video, mock_resolve, mock_rbac
    ):
        mock_access = MagicMock()
        mock_access.is_allowed.return_value = True
        mock_rbac.check_access.return_value = mock_access

        resolved = _video(size=10 * 1024 * 1024, title="Small Video")
        mock_resolve.return_value = resolved

        self.update.message.text = "https://www.bilibili.com/video/BV1abc"

        await bot_module.media_message_handler(self.update, self.context)

        mock_rbac.check_access.assert_any_call(12345, -1002058191932, "fetch_metadata")
        mock_rbac.check_access.assert_any_call(
            12345, -1002058191932, "preview_video", dry_run=True
        )
        # The quota charge lands in _upload_resolved_video after the send
        # succeeds -- not here, where only the decision was made.

        mock_handle_video.assert_called_once_with(self.update, self.context, resolved)
        mock_send_card.assert_not_called()

    @patch("daphne.bot.rbac_service")
    @patch("daphne.bot.resolve_video")
    @patch("daphne.bot._upload_resolved_video")
    @patch("daphne.bot.send_video_card")
    async def test_media_message_handler_card_path(
        self, mock_send_card, mock_handle_video, mock_resolve, mock_rbac
    ):
        mock_fetch_allowed = MagicMock()
        mock_fetch_allowed.is_allowed.return_value = True

        mock_preview_denied = MagicMock()
        mock_preview_denied.is_allowed.return_value = False
        mock_preview_denied.is_rate_limited.return_value = False

        def mock_check_access(user_id, chat_id, cmd, dry_run=False):
            if cmd == "fetch_metadata":
                return mock_fetch_allowed
            if cmd == "preview_video":
                return mock_preview_denied
            return MagicMock()

        mock_rbac.check_access.side_effect = mock_check_access

        resolved = _video(size=10 * 1024 * 1024, title="Small Video No Permission")
        mock_resolve.return_value = resolved

        self.update.message.text = "https://www.bilibili.com/video/BV1abc"

        await bot_module.media_message_handler(self.update, self.context)

        mock_rbac.check_access.assert_any_call(12345, -1002058191932, "fetch_metadata")
        mock_rbac.check_access.assert_any_call(
            12345, -1002058191932, "preview_video", dry_run=True
        )

        mock_handle_video.assert_not_called()
        mock_send_card.assert_called_once_with(
            self.update,
            resolved,
            bot_module.sender_attribution(self.update.effective_user),
            "Preview Not Allowed (direct download only)",
        )

    @patch("daphne.bot.rbac_service")
    @patch("daphne.bot.resolve_video")
    async def test_an_unreadable_link_keeps_the_message_and_names_the_reason(
        self, mock_resolve, mock_rbac
    ):
        from daphne.video import Unreadable
        from matcha import Reason

        mock_access = MagicMock()
        mock_access.is_allowed.return_value = True
        mock_rbac.check_access.return_value = mock_access
        mock_resolve.side_effect = Unreadable(Reason.NOT_FOUND)

        self.update.message.text = "https://www.bilibili.com/video/BV1abc"
        await bot_module.media_message_handler(self.update, self.context)

        edited = self.status.edit_text.call_args_list[-1][0][0]
        self.assertIn("gone", edited)
        self.assertIn("original link was kept", edited)
        self.update.message.delete.assert_not_called()

    @patch("daphne.bot.rbac_service")
    @patch("daphne.bot.resolve_video")
    async def test_an_out_of_range_part_tells_the_user_the_real_count(
        self, mock_resolve, mock_rbac
    ):
        # The bounds message is the instruction, so the chat reads it rather than a
        # generic "extractor failed": the chain stops instead of retrying yt-dlp.
        from daphne.bilibili import PartOutOfRangeError

        mock_access = MagicMock()
        mock_access.is_allowed.return_value = True
        mock_rbac.check_access.return_value = mock_access
        mock_resolve.side_effect = PartOutOfRangeError("This video has 2 parts, not 9")

        self.update.message.text = "https://www.bilibili.com/video/BV1abc?p=9"
        await bot_module.media_message_handler(self.update, self.context)

        edited = self.status.edit_text.call_args_list[-1][0][0]
        self.assertIn("This video has 2 parts, not 9", edited)
        self.assertIn("original link was kept", edited)
        self.update.message.delete.assert_not_called()

    @patch("daphne.bot.rbac_service")
    @patch("daphne.bot.resolve_video")
    @patch("daphne.bot._upload_resolved_video")
    @patch("daphne.bot.send_video_card")
    async def test_a_priced_video_over_the_telegram_limit_becomes_a_card(
        self, mock_send_card, mock_handle_video, mock_resolve, mock_rbac
    ):
        mock_access = MagicMock()
        mock_access.is_allowed.return_value = True
        mock_rbac.check_access.return_value = mock_access

        resolved = _video(size=3 * 1024 * 1024 * 1024)
        mock_resolve.return_value = resolved

        self.update.message.text = "https://www.bilibili.com/video/BV1abc"
        await bot_module.media_message_handler(self.update, self.context)

        mock_handle_video.assert_not_called()
        mock_send_card.assert_called_once_with(
            self.update,
            resolved,
            bot_module.sender_attribution(self.update.effective_user),
            "Video is over Telegram's 2GiB limit",
        )

    @patch("daphne.bot.rbac_service")
    @patch("daphne.bot.resolve_video")
    @patch("daphne.bot._upload_resolved_video")
    @patch("daphne.bot.send_video_card")
    async def test_a_video_with_no_size_becomes_a_card(
        self, mock_send_card, mock_handle_video, mock_resolve, mock_rbac
    ):
        mock_access = MagicMock()
        mock_access.is_allowed.return_value = True
        mock_rbac.check_access.return_value = mock_access

        resolved = _video()
        mock_resolve.return_value = resolved

        self.update.message.text = "https://www.bilibili.com/video/BV1abc"
        await bot_module.media_message_handler(self.update, self.context)

        mock_handle_video.assert_not_called()
        mock_send_card.assert_called_once_with(
            self.update,
            resolved,
            bot_module.sender_attribution(self.update.effective_user),
            "Video Details",
        )

    @patch("daphne.bot.set_reaction", new_callable=AsyncMock)
    @patch("daphne.bot.rbac_service")
    async def test_unwhitelisted_chat_drops_silently_without_reaction_or_reply(
        self, mock_rbac, mock_reaction
    ):
        denied = MagicMock()
        denied.is_allowed.return_value = False
        denied.is_rate_limited.return_value = False
        denied.reason = "Chat not in whitelist"
        mock_rbac.check_access.return_value = denied
        mock_rbac.chats = {}
        mock_rbac.is_admin.return_value = False

        self.update.message.text = "https://x.com/user/status/123"
        await bot_module.media_message_handler(self.update, self.context)

        mock_reaction.assert_not_awaited()
        self.update.message.reply_text.assert_not_called()

    @patch("daphne.bot.rbac_service")
    @patch("daphne.bot.download_video")
    @patch("daphne.bot.probe_video_dimensions", return_value=(1280, 720, 60))
    @patch("os.path.getsize", return_value=15 * 1024 * 1024)
    async def test_download_button_callback_success(
        self, mock_getsize, mock_probe, mock_download, mock_rbac
    ):
        mock_access = MagicMock()
        mock_access.is_allowed.return_value = True
        mock_rbac.check_access.return_value = mock_access

        mock_download.return_value = "/tmp/video.mp4"

        # The card stored the resolved video, so the button does not look it up again.
        bot_module.CALLBACK_URL_CACHE["testshort"] = _video(
            size=15 * 1024 * 1024, title="Downloaded Video"
        )

        query = AsyncMock()
        query.data = "dl:testshort"
        query.from_user.id = 12345
        query.message.chat.id = -1002058191932
        query.edit_message_text = AsyncMock()
        query.message.delete = AsyncMock()
        query.message.reply_to_message = AsyncMock()

        callback_update = MagicMock()
        callback_update.callback_query = query

        with patch("builtins.open", unittest.mock.mock_open()):
            await bot_module.download_button_callback(callback_update, self.context)

        query.answer.assert_called_once()
        mock_rbac.check_access.assert_called_once_with(
            12345, -1002058191932, "download_video"
        )
        mock_download.assert_called_once()
        self.context.bot.send_video.assert_called_once()
        query.message.delete.assert_called_once()
        query.message.reply_to_message.delete.assert_called_once()


class TestReactions(unittest.IsolatedAsyncioTestCase):
    async def test_set_reaction_sends_emoji(self):
        message = MagicMock()
        message.set_reaction = AsyncMock()
        await bot_module.set_reaction(message, bot_module.REACTION_WORKING)
        message.set_reaction.assert_awaited_once()
        reaction = message.set_reaction.await_args.kwargs["reaction"]
        self.assertEqual(len(reaction), 1)
        self.assertEqual(reaction[0].emoji, bot_module.REACTION_WORKING)

    async def test_set_reaction_none_clears(self):
        message = MagicMock()
        message.set_reaction = AsyncMock()
        await bot_module.set_reaction(message, None)
        message.set_reaction.assert_awaited_once_with(reaction=[])

    async def test_set_reaction_no_message_is_noop(self):
        # Should not raise.
        await bot_module.set_reaction(None, bot_module.REACTION_DONE)

    async def test_set_reaction_swallows_errors(self):
        message = MagicMock()
        message.set_reaction = AsyncMock(side_effect=Exception("no rights"))
        # Must not propagate.
        await bot_module.set_reaction(message, bot_module.REACTION_FAILED)

    async def test_decide_delivery_sets_done_reaction_when_card_kept(self):
        update = MagicMock()
        update.effective_user.id = 1
        update.effective_chat.id = 2
        update.message = MagicMock()
        video = _video(size=10**9)
        with (
            patch.object(bot_module, "send_video_card", new_callable=AsyncMock) as card,
            patch.object(bot_module, "set_reaction", new_callable=AsyncMock) as react,
            patch.object(bot_module.rbac_service, "check_access") as access,
        ):
            access.return_value.is_allowed.return_value = False
            await bot_module.decide_delivery(update, video, "alice")
        card.assert_awaited_once()
        react.assert_awaited_once_with(update.message, bot_module.REACTION_DONE)

    async def test_delete_original_message_sets_done_when_kept(self):
        for kind, setup in (
            ("reply", lambda m: setattr(m, "reply_to_message", MagicMock())),
            ("topic", lambda m: setattr(m, "is_topic_message", True)),
            (
                "failed_delete",
                lambda m: setattr(
                    m, "delete", AsyncMock(side_effect=RuntimeError("no"))
                ),
            ),
        ):
            with self.subTest(kind=kind):
                update = MagicMock()
                msg = MagicMock()
                msg.reply_to_message = None
                msg.is_topic_message = False
                msg.delete = AsyncMock()
                setup(msg)
                update.message = msg
                with patch.object(
                    bot_module, "set_reaction", new_callable=AsyncMock
                ) as react:
                    await bot_module.delete_original_message(update)
                react.assert_awaited_once_with(msg, bot_module.REACTION_DONE)
                if kind in ("reply", "topic"):
                    msg.delete.assert_not_awaited()


class TestConcurrencyConfig(unittest.TestCase):
    def test_defaults_when_unset(self):
        with patch("daphne.config.app_config", return_value={}):
            self.assertEqual(max_concurrent_downloads(), 3)
            self.assertEqual(max_user_concurrent_downloads(), 1)

    def test_reads_configured_values(self):
        cfg = {"max_concurrent_downloads": 5, "max_user_concurrent_downloads": 2}
        with patch("daphne.config.app_config", return_value=cfg):
            self.assertEqual(max_concurrent_downloads(), 5)
            self.assertEqual(max_user_concurrent_downloads(), 2)

    def test_invalid_values_fall_back(self):
        cfg = {"max_concurrent_downloads": "x", "max_user_concurrent_downloads": None}
        with patch("daphne.config.app_config", return_value=cfg):
            self.assertEqual(max_concurrent_downloads(), 3)
            self.assertEqual(max_user_concurrent_downloads(), 1)


class TestDownloadSlot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Reset the lazily-created module-level semaphores between tests.
        bot_module._global_download_semaphore = None
        bot_module._user_download_semaphores.clear()

    async def test_user_slot_serializes_and_notifies_when_busy(self):
        with (
            patch("daphne.bot.max_concurrent_downloads", return_value=5),
            patch("daphne.bot.max_user_concurrent_downloads", return_value=1),
        ):
            order: list[str] = []
            holding = asyncio.Event()
            release = asyncio.Event()

            async def first():
                async with bot_module.download_slot(1):
                    order.append("first-acquire")
                    holding.set()
                    await release.wait()
                order.append("first-release")

            waited = AsyncMock()

            async def second():
                await holding.wait()
                async with bot_module.download_slot(1, on_wait=waited):
                    order.append("second-acquire")

            t1 = asyncio.create_task(first())
            t2 = asyncio.create_task(second())

            await holding.wait()
            await asyncio.sleep(0.01)  # let `second` reach the busy slot
            # The per-user limit is 1, so `second` must still be waiting.
            self.assertNotIn("second-acquire", order)
            waited.assert_awaited_once()

            release.set()
            await asyncio.gather(t1, t2)
            self.assertEqual(
                order, ["first-acquire", "first-release", "second-acquire"]
            )

    async def test_no_notify_when_slot_free(self):
        with (
            patch("daphne.bot.max_concurrent_downloads", return_value=5),
            patch("daphne.bot.max_user_concurrent_downloads", return_value=1),
        ):
            waited = AsyncMock()
            async with bot_module.download_slot(7, on_wait=waited):
                pass
            waited.assert_not_awaited()


class TestCallbackCacheBound(unittest.TestCase):
    def test_callback_cache_drops_the_oldest_entry_past_its_limit(self):
        with (
            patch.object(bot_module, "CALLBACK_URL_CACHE", {}),
            patch.object(bot_module, "CALLBACK_CACHE_LIMIT", 2),
        ):
            for index in range(3):
                bot_module._remember_callback(f"s{index}", _video(url=f"url{index}"))
            self.assertEqual(list(bot_module.CALLBACK_URL_CACHE), ["s1", "s2"])


if __name__ == "__main__":
    unittest.main()
