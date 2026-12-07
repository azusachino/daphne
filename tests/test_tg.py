import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from aiogram import Bot
from aiogram.types import Chat, Message, Update, User

from daphne import bot as bot_module
from daphne.tg import TelegramMessage, build_bot, failure_reason, send_image_groups


class TestFailureReason(unittest.TestCase):
    def test_names_status_and_hides_request_urls(self):
        request = httpx.Request("GET", "https://example.invalid/token-in-path")
        status = httpx.HTTPStatusError(
            "bad gateway",
            request=request,
            response=httpx.Response(502, request=request),
        )
        self.assertEqual(failure_reason(status), "HTTP 502")
        self.assertEqual(failure_reason(httpx.ConnectError("refused")), "ConnectError")
        self.assertEqual(
            failure_reason(ValueError("Pixiv returned an invalid image URL")),
            "ValueError: Pixiv returned an invalid image URL",
        )


class TestTelegramBoundary(unittest.IsolatedAsyncioTestCase):
    async def test_image_groups_separate_large_files_and_cap_album_size(self):
        bot = MagicMock()
        bot.send_media_group = AsyncMock()
        bot.send_photo = AsyncMock()
        bot.send_document = AsyncMock()
        images = [(b"small", f"{i}.jpg") for i in range(11)] + [
            (b"x" * 10_000_001, "large1.jpg"),
            (b"x" * 10_000_001, "large2.jpg"),
        ]
        await send_image_groups(bot, 1, images, "caption", "HTML")
        first, second = [
            call.kwargs["media"] for call in bot.send_media_group.await_args_list
        ]
        self.assertEqual(len(first), 10)
        self.assertEqual([item.type for item in second], ["document", "document"])
        self.assertEqual(first[0].caption, "caption")
        bot.send_photo.assert_awaited_once()
        self.assertIsNone(second[0].caption)

    async def test_reply_text_translates_preview_option_and_wraps_result(self):
        raw_message = MagicMock()
        raw_message.answer = AsyncMock(return_value=MagicMock())
        message = TelegramMessage(raw_message)

        result = await message.reply_text("hello", disable_web_page_preview=True)

        raw_message.answer.assert_awaited_once()
        kwargs = raw_message.answer.await_args.kwargs
        self.assertTrue(kwargs["link_preview_options"].is_disabled)
        self.assertIsInstance(result, TelegramMessage)

    def test_build_bot_uses_single_local_api_base(self):
        raw_bot = MagicMock()
        session = MagicMock()
        api = MagicMock()
        with (
            patch("daphne.tg.Bot", return_value=raw_bot) as bot_class,
            patch("daphne.tg.AiohttpSession", return_value=session) as session_class,
            patch(
                "daphne.tg.TelegramAPIServer.from_base", return_value=api
            ) as from_base,
            patch("daphne.tg.telegram_api_url", return_value="http://telegram:8081/"),
        ):
            bot = build_bot("token")

        from_base.assert_called_once_with("http://telegram:8081", is_local=True)
        session_class.assert_called_once()
        self.assertEqual(session_class.call_args.kwargs["api"], api)
        bot_class.assert_called_once()
        self.assertEqual(
            bot_class.call_args.kwargs["default"].parse_mode.value,
            "HTML",
        )
        self.assertIs(bot.raw, raw_bot)

    async def test_dispatcher_feeds_native_update_to_compatibility_handler(self):
        message = Message(
            message_id=1,
            date=datetime.now(timezone.utc),
            chat=Chat(id=7, type="private"),
            from_user=User(id=9, is_bot=False, first_name="Test"),
            text="/start",
        )
        raw_bot = Bot("123:token")
        with (
            patch.object(bot_module, "start_command", new_callable=AsyncMock) as start,
            patch.object(bot_module, "log_update", new_callable=AsyncMock),
        ):
            await bot_module.build_dispatcher().feed_update(
                raw_bot, Update(update_id=1, message=message)
            )

        start.assert_awaited_once()
        adapted_update = start.await_args.args[0]
        self.assertEqual(adapted_update.message.text, "/start")
        await raw_bot.session.close()

    async def test_dispatcher_logs_unhandled_handler_errors(self):
        message = Message(
            message_id=1,
            date=datetime.now(timezone.utc),
            chat=Chat(id=7, type="private"),
            from_user=User(id=9, is_bot=False, first_name="Test"),
            text="/start",
        )
        raw_bot = Bot("123:token")
        with (
            patch.object(
                bot_module,
                "start_command",
                new=AsyncMock(side_effect=RuntimeError("handler failed")),
            ),
            patch.object(bot_module, "log_update", new_callable=AsyncMock),
            self.assertLogs("daphne.bot", level="ERROR") as logs,
        ):
            await bot_module.build_dispatcher().feed_update(
                raw_bot, Update(update_id=2, message=message)
            )

        self.assertTrue(any("Unhandled update error" in line for line in logs.output))
        await raw_bot.session.close()


class TestSpoilerDelivery(unittest.IsolatedAsyncioTestCase):
    async def test_send_photo_or_document_passes_spoiler_only_to_photo(self):
        from daphne.tg import send_photo_or_document

        bot = MagicMock()
        bot.send_photo = AsyncMock()
        bot.send_document = AsyncMock()
        await send_photo_or_document(
            bot, 1, b"img", "a.jpg", "cap", "HTML", has_spoiler=True
        )
        self.assertTrue(bot.send_photo.await_args.kwargs["has_spoiler"])
        bot.send_document.assert_not_awaited()

        bot.send_photo = AsyncMock(side_effect=Exception("dimensions"))
        await send_photo_or_document(
            bot, 1, b"img", "a.jpg", "cap", "HTML", has_spoiler=True
        )
        bot.send_document.assert_awaited_once()
        self.assertNotIn("has_spoiler", bot.send_document.await_args.kwargs)

    async def test_send_image_groups_spoiler_on_photos_only_not_documents(self):
        from aiogram.types import InputMediaDocument, InputMediaPhoto

        bot = MagicMock()
        bot.send_media_group = AsyncMock()
        bot.send_document = AsyncMock()
        images = [
            (b"a" * 10, "1.jpg"),
            (b"b" * 10, "2.jpg"),
            (b"c" * 10_000_001, "3.png"),
            (b"d" * 10_000_001, "4.png"),
        ]
        await send_image_groups(bot, 1, images, "caption", "HTML", has_spoiler=True)
        self.assertEqual(bot.send_media_group.await_count, 2)
        photo_media = bot.send_media_group.await_args_list[0].kwargs["media"]
        doc_media = bot.send_media_group.await_args_list[1].kwargs["media"]
        self.assertTrue(all(isinstance(m, InputMediaPhoto) for m in photo_media))
        self.assertTrue(all(m.has_spoiler is True for m in photo_media))
        self.assertTrue(all(isinstance(m, InputMediaDocument) for m in doc_media))
        self.assertTrue(all(getattr(m, "has_spoiler", None) is None for m in doc_media))


if __name__ == "__main__":
    unittest.main()
