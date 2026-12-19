import logging
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2
import matcha

from daphne.twitter import (
    USER_AGENT,
    X_RESOLVE_FAILED_TEXT,
    article_media_lists,
    article_preview_text,
    build_caption,
    contains_twitter_link,
    extract_hashtags,
    extract_twitter_link,
    handle_twitter_links,
    send_media_group_helper,
    send_video_helper,
    send_videos,
    without_tagged_hashtags,
)


class TestTwitterExtraction(unittest.TestCase):
    def test_article_preview_uses_passages_and_truncates(self):
        preview, truncated = article_preview_text(
            {
                "title": "Ignored title",
                "preview_text": "fallback preview",
                "content": {
                    "blocks": [
                        {"type": "header-one", "text": "Ignored title"},
                        {"type": "unstyled", "text": "First passage."},
                        {"type": "atomic", "text": "media placeholder"},
                        {"type": "unstyled", "text": "x" * 800},
                    ]
                },
            }
        )

        self.assertTrue(truncated)
        self.assertIn("First passage.", preview)
        self.assertNotIn("media placeholder", preview)
        self.assertLessEqual(len(preview), 650)

    def test_article_media_lists_supports_images_videos_and_gifs(self):
        photos, videos, gifs = article_media_lists(
            {
                "media_entities": [
                    {
                        "type": "apiimage",
                        "media_info": {
                            "original_img_url": "https://pbs.twimg.com/1.jpg"
                        },
                    },
                    {
                        "type": "apivideo",
                        "media_info": {
                            "variants": [
                                {
                                    "url": "https://video.twimg.com/live.m3u8",
                                    "bitrate": 1,
                                },
                                {
                                    "url": "https://video.twimg.com/low.mp4",
                                    "bitrate": 1,
                                },
                                {
                                    "url": "https://video.twimg.com/high.mp4",
                                    "bitrate": 2,
                                },
                            ],
                        },
                    },
                    {
                        "type": "apigif",
                        "media_info": {
                            "variants": [{"url": "https://video.twimg.com/gif.mp4"}]
                        },
                    },
                ]
            }
        )

        self.assertEqual(photos, ["https://pbs.twimg.com/1.jpg"])
        self.assertEqual(videos, ["https://video.twimg.com/high.mp4"])
        self.assertEqual(gifs, ["https://video.twimg.com/gif.mp4"])

    def test_user_agent_is_honest_daphne_agent(self):
        # Not matcha's agent: this process is daphne, and it says so.
        self.assertTrue(USER_AGENT.startswith("daphne/"))
        self.assertNotEqual(USER_AGENT, matcha.x.USER_AGENT)

    def test_contains_twitter_link(self):
        self.assertTrue(
            contains_twitter_link("Check this out: https://twitter.com/jack/status/20")
        )
        self.assertTrue(
            contains_twitter_link("Check this out: https://x.com/jack/status/20?s=19")
        )
        self.assertTrue(
            contains_twitter_link(
                "Check this out: https://fxtwitter.com/jack/status/20"
            )
        )
        self.assertTrue(
            contains_twitter_link(
                "Check this out: https://vxtwitter.com/jack/status/20"
            )
        )
        self.assertTrue(
            contains_twitter_link("Check this out: https://fixupx.com/jack/status/20")
        )
        self.assertTrue(
            contains_twitter_link("Check this out: https://www.x.com/jack/status/20")
        )
        self.assertFalse(
            contains_twitter_link("Check this out: https://google.com/jack/status/20")
        )
        self.assertFalse(
            contains_twitter_link("Check this out: https://twitter.com/jack")
        )

    def test_extract_twitter_link(self):
        res = extract_twitter_link(
            "Check this out: https://twitter.com/jack/status/20?s=20"
        )
        self.assertIsNotNone(res)
        domain, username, tweet_id = res
        self.assertEqual(domain, "twitter.com")
        self.assertEqual(username, "jack")
        self.assertEqual(tweet_id, "20")

        res = extract_twitter_link("https://x.com/some_user/status/1234567890")
        self.assertIsNotNone(res)
        domain, username, tweet_id = res
        self.assertEqual(domain, "x.com")
        self.assertEqual(username, "some_user")
        self.assertEqual(tweet_id, "1234567890")


class TestSendVideoHelper(unittest.IsolatedAsyncioTestCase):
    async def test_send_video_helper_passes_dimensions(self):
        bot = MagicMock()
        bot.send_video = AsyncMock()

        await send_video_helper(
            bot,
            123,
            "https://video.twimg.com/vid/avc1/960x720/main.mp4",
            "caption",
            width=960,
            height=720,
            duration=487,
        )

        bot.send_video.assert_awaited_once_with(
            chat_id=123,
            video="https://video.twimg.com/vid/avc1/960x720/main.mp4",
            caption="caption",
            supports_streaming=True,
            width=960,
            height=720,
            duration=487,
        )


class TestTwitterHandler(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.update = MagicMock()
        self.update.message = MagicMock()
        self.update.message.chat_id = 123456
        self.update.message.reply_to_message = None
        self.update.message.is_topic_message = False
        self.update.message.delete = AsyncMock()

        self.user = MagicMock()
        self.user.username = "test_user"
        self.user.full_name = "Test User Full Name"
        self.update.effective_user = self.user

        self.context = MagicMock()
        self.context.bot = MagicMock()
        self.context.bot.send_photo = AsyncMock()
        self.context.bot.send_video = AsyncMock()
        self.context.bot.send_animation = AsyncMock()
        self.context.bot.send_media_group = AsyncMock()
        self.context.bot.send_message = AsyncMock()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_no_media_sends_html_message(self, mock_get):
        # API succeeds, but tweet has no media
        self.update.message.text = "Here: https://x.com/jack/status/20"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "20",
                "text": "just setting up my twttr",
                "url": "https://x.com/jack/status/20",
                "author": {"screen_name": "jack", "name": "jack"},
                "media": {"photos": [], "videos": []},
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        # It should send an HTML text message, not a bare fxtwitter URL
        self.context.bot.send_message.assert_called_once()
        _, kwargs = self.context.bot.send_message.call_args
        self.assertEqual(kwargs["chat_id"], 123456)
        self.assertNotIn("parse_mode", kwargs)
        self.assertIn("just setting up my twttr", kwargs["text"])
        self.assertIn("https://x.com/jack/status/20", kwargs["text"])
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_single_photo_success(self, mock_get):
        self.update.message.text = "Check: https://twitter.com/nasa/status/999"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "999",
                "text": "Beautiful space view #NASA #Hubble",
                "author": {"screen_name": "nasa", "name": "NASA"},
                "media": {
                    "photos": [{"url": "https://pbs.twimg.com/media/test.jpg"}],
                    "videos": [],
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        # Should send single photo
        self.context.bot.send_photo.assert_called_once()
        kwargs = self.context.bot.send_photo.call_args[1]
        self.assertEqual(kwargs["chat_id"], 123456)
        self.assertEqual(kwargs["photo"], "https://pbs.twimg.com/media/test.jpg")
        self.assertNotIn("parse_mode", kwargs)
        self.assertIn("Beautiful space view", kwargs["caption"])
        self.assertIn("#twitter #nasa #hubble", kwargs["caption"])
        self.assertIn("#twitter #nasa #hubble", kwargs["caption"])
        self.assertIn("via @test_user", kwargs["caption"])
        self.assertIn("https://twitter.com/nasa/status/999", kwargs["caption"])
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_multi_photo_success(self, mock_get):
        self.update.message.text = "https://x.com/nasa/status/999"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "999",
                "text": "Check these photos",
                "author": {"screen_name": "nasa", "name": "NASA"},
                "media": {
                    "photos": [
                        {"url": "https://pbs.twimg.com/media/1.jpg"},
                        {"url": "https://pbs.twimg.com/media/2.jpg"},
                    ],
                    "videos": [],
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        # Should send media group
        self.context.bot.send_media_group.assert_called_once()
        kwargs = self.context.bot.send_media_group.call_args[1]
        self.assertEqual(kwargs["chat_id"], 123456)
        media_group = kwargs["media"]
        self.assertEqual(len(media_group), 2)
        self.assertEqual(media_group[0].media, "https://pbs.twimg.com/media/1.jpg")
        self.assertEqual(media_group[1].media, "https://pbs.twimg.com/media/2.jpg")
        self.assertIn("Check these photos", media_group[0].caption)
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_video_success(self, mock_get):
        self.update.message.text = "https://x.com/nasa/status/999"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "999",
                "text": "Rocket launch video",
                "author": {"screen_name": "nasa", "name": "NASA"},
                "media": {
                    "photos": [],
                    "videos": [
                        {
                            "url": "https://video.twimg.com/vid/avc1/2160x3840/high.mp4?tag=29",
                            "type": "video",
                            "formats": [
                                {
                                    "url": "https://video.twimg.com/vid/avc1/720x1280/safe.mp4?tag=29",
                                    "container": "mp4",
                                    "codec": "h264",
                                    "bitrate": 1280000,
                                },
                                {
                                    "url": "https://video.twimg.com/vid/avc1/2160x3840/high.mp4?tag=29",
                                    "container": "mp4",
                                    "codec": "h264",
                                    "bitrate": 4000000,
                                },
                            ],
                        }
                    ],
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        # Should send video
        self.context.bot.send_video.assert_called_once()
        kwargs = self.context.bot.send_video.call_args[1]
        self.assertEqual(kwargs["chat_id"], 123456)
        self.assertEqual(
            kwargs["video"],
            "https://video.twimg.com/vid/avc1/720x1280/safe.mp4?tag=29",
        )
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_mixed_media_sends_photos_and_video(self, mock_get):
        self.update.message.text = "https://x.com/nasa/status/999"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "999",
                "text": "Mixed media #NASA",
                "url": "https://twitter.com/nasa/status/999",
                "media": {
                    "all": [
                        {"url": "https://pbs.twimg.com/media/1.jpg", "type": "photo"},
                        {"url": "https://pbs.twimg.com/media/2.jpg", "type": "photo"},
                        {"url": "https://video.twimg.com/test.mp4", "type": "video"},
                    ]
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        self.context.bot.send_media_group.assert_called_once()
        self.context.bot.send_video.assert_awaited_once()
        media_group = self.context.bot.send_media_group.call_args[1]["media"]
        self.assertEqual(
            [item.media for item in media_group],
            ["https://pbs.twimg.com/media/1.jpg", "https://pbs.twimg.com/media/2.jpg"],
        )
        self.assertIn("Mixed media", media_group[0].caption)
        self.assertNotIn("Mixed media #NASA", media_group[0].caption)
        self.assertIn("#twitter #nasa", media_group[0].caption)
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_mp4_gifs_form_own_video_album(self, mock_get):
        self.update.message.text = "https://x.com/nasa/status/999"
        response = MagicMock(spec=httpx2.Response)
        response.status_code = 200
        response.json.return_value = {
            "code": 200,
            "tweet": {
                "text": "Animation and video",
                "media": {
                    "all": [
                        {"url": "https://video.twimg.com/one.mp4", "type": "gif"},
                        {"url": "https://video.twimg.com/two.mp4", "type": "gif"},
                    ]
                },
            },
        }
        mock_get.return_value = response
        await handle_twitter_links(self.update, self.context)
        media = self.context.bot.send_media_group.await_args.kwargs["media"]
        self.assertEqual([item.type for item in media], ["video", "video"])
        self.context.bot.send_animation.assert_not_called()
        self.update.message.delete.assert_awaited_once()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_partial_failure_keeps_original(self, mock_get):
        self.update.message.text = "https://x.com/nasa/status/999"
        response = MagicMock(spec=httpx2.Response)
        response.status_code = 200
        response.json.return_value = {
            "code": 200,
            "tweet": {
                "text": "Mixed",
                "media": {
                    "all": [
                        {"url": "https://pbs.twimg.com/a.jpg", "type": "photo"},
                        {"url": "https://video.twimg.com/a.gif", "type": "gif"},
                    ]
                },
            },
        }
        mock_get.return_value = response
        self.context.bot.send_animation.side_effect = Exception("refused")
        with patch("daphne.twitter.download_bytes", side_effect=Exception("offline")):
            await handle_twitter_links(self.update, self.context)
        self.context.bot.send_photo.assert_awaited_once()
        self.update.message.delete.assert_not_awaited()

    @patch("daphne.twitter.download_bytes", return_value=b"video")
    async def test_video_album_retries_as_upload(self, mock_download):
        self.context.bot.send_media_group.side_effect = [Exception("URL refused"), None]
        await send_videos(self.context.bot, 123, ["one", "two"], "caption", {})
        group = self.context.bot.send_media_group.await_args.kwargs["media"]
        self.assertEqual([item.type for item in group], ["video", "video"])
        self.assertEqual(group[0].media.data, b"video")
        self.assertEqual(group[0].caption, "caption")
        self.assertEqual(mock_download.await_count, 2)
        self.context.bot.send_video.assert_not_awaited()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_gif_success(self, mock_get):
        self.update.message.text = "https://x.com/nasa/status/999"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "999",
                "text": "Rocket launch gif",
                "author": {"screen_name": "nasa", "name": "NASA"},
                "media": {
                    "photos": [],
                    "videos": [
                        {"url": "https://video.twimg.com/test.gif", "type": "gif"}
                    ],
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        # Should send animation
        self.context.bot.send_animation.assert_called_once()
        kwargs = self.context.bot.send_animation.call_args[1]
        self.assertEqual(kwargs["chat_id"], 123456)
        self.assertEqual(kwargs["animation"], "https://video.twimg.com/test.gif")
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.logger.warning")
    @patch("daphne.twitter.httpx2.AsyncClient.get")
    @patch("daphne.twitter.download_bytes")
    async def test_handle_media_send_by_url_fails_downloads_bytes(
        self, mock_download, mock_get, mock_log_warn
    ):
        self.update.message.text = "https://x.com/nasa/status/999"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "999",
                "text": "A photo",
                "author": {"screen_name": "nasa", "name": "NASA"},
                "media": {
                    "photos": [{"url": "https://pbs.twimg.com/media/test.jpg"}],
                    "videos": [],
                },
            },
        }
        mock_get.return_value = mock_response

        # First call to send_photo raises exception, second succeeds
        self.context.bot.send_photo.side_effect = [
            Exception("Failed to send by URL"),
            None,
        ]
        mock_download.return_value = b"image_data"

        await handle_twitter_links(self.update, self.context)

        # Verified that send_photo is called twice
        self.assertEqual(self.context.bot.send_photo.call_count, 2)
        # First call tried with URL
        self.assertEqual(
            self.context.bot.send_photo.call_args_list[0][1]["photo"],
            "https://pbs.twimg.com/media/test.jpg",
        )
        # Second call uploads the downloaded bytes.
        photo_arg = self.context.bot.send_photo.call_args_list[1][1]["photo"]
        self.assertEqual(photo_arg.data, b"image_data")
        self.assertEqual(photo_arg.filename, "photo.jpg")

        mock_download.assert_called_once_with("https://pbs.twimg.com/media/test.jpg")
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.download_bytes", return_value=b"image_data")
    async def test_media_group_fallback_uses_aiogram_input_files(self, mock_download):
        bot = MagicMock()
        bot.send_media_group = AsyncMock(side_effect=[Exception("URL rejected"), None])

        await send_media_group_helper(
            bot,
            123456,
            ["https://pbs.twimg.com/media/1.jpg", "https://pbs.twimg.com/media/2.jpg"],
            "caption",
        )

        media = bot.send_media_group.call_args_list[1].kwargs["media"]
        self.assertEqual(len(media), 2)
        self.assertEqual(media[0].media.filename, "photo_0.jpg")
        self.assertEqual(mock_download.await_count, 2)

    @patch("daphne.twitter.download_bytes")
    async def test_oversized_images_form_separate_document_album(self, mock_download):
        mock_download.side_effect = [
            b"small",
            b"x" * 10_000_001,
            b"small",
            b"x" * 10_000_001,
        ]
        bot = MagicMock()
        bot.send_media_group = AsyncMock(
            side_effect=[Exception("URL rejected"), None, None]
        )
        await send_media_group_helper(bot, 123, ["a", "b", "c", "d"], "caption")
        photo_album = bot.send_media_group.await_args_list[1].kwargs["media"]
        document_album = bot.send_media_group.await_args_list[2].kwargs["media"]
        self.assertEqual([item.type for item in photo_album], ["photo", "photo"])
        self.assertEqual(
            [item.type for item in document_album], ["document", "document"]
        )
        self.assertEqual(photo_album[0].caption, "caption")
        self.assertIsNone(document_album[0].caption)

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_single_photo_uses_api_author_not_url_username(self, mock_get):
        # URL says "nasa", but X redirects any username segment to the tweet
        # by ID regardless of what's typed - the API's author record is
        # authoritative, and can differ (renamed handle, wrong guess, etc).
        self.update.message.text = "https://twitter.com/nasa/status/999"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "999",
                "text": "Beautiful space view",
                "author": {"screen_name": "NASAHubble", "name": "Hubble"},
                "media": {
                    "photos": [{"url": "https://pbs.twimg.com/media/test.jpg"}],
                    "videos": [],
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        kwargs = self.context.bot.send_photo.call_args[1]
        self.assertIn("#twitter #nasahubble", kwargs["caption"])

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_no_author_skips_author_hashtag(self, mock_get):
        self.update.message.text = "https://x.com/jack/status/20"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "20",
                "text": "no author record at all",
                "media": {"photos": [], "videos": []},
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        _, kwargs = self.context.bot.send_message.call_args
        # No author record from the API -> no author hashtag at all. No
        # fallback to the URL's username ("jack") for the tag.
        self.assertNotIn("#jack", kwargs["text"])
        self.assertIn("#twitter", kwargs["text"])

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_author_hashtag_not_duplicated_with_text_hashtag(
        self, mock_get
    ):
        # X handles can't contain spaces/non-ASCII (that edge case is covered
        # for Instagram/YouTube uploader display names instead, which can).
        # The Twitter-specific edge case is dedup: the author's own handle
        # already appearing as a hashtag in the tweet text shouldn't be
        # added twice.
        self.update.message.text = "https://x.com/nasa/status/999"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "999",
                "text": "Check this out #NASA",
                "author": {"screen_name": "nasa", "name": "NASA"},
                "media": {"photos": [], "videos": []},
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        _, kwargs = self.context.bot.send_message.call_args
        self.assertIn("#twitter #nasa", kwargs["text"])
        self.assertEqual(kwargs["text"].count("#nasa"), 1)

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_article_sends_cover_photo_with_title_and_preview(
        self, mock_get
    ):
        # X Articles (long-form posts) carry an empty `text` (just the t.co
        # link) and `media: null` — content lives under `article` instead.
        self.update.message.text = (
            "https://x.com/waterloo_intern/status/2081762065392541951"
        )

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "2081762065392541951",
                "text": "",
                "url": "https://x.com/waterloo_intern/status/2081762065392541951",
                "author": {"screen_name": "waterloo_intern", "name": "ali"},
                "media": None,
                "article": {
                    "title": "22580: From GPT2 to Kimi3, Explained",
                    "preview_text": "Twenty-two thousand five hundred and eighty...",
                    "cover_media": {
                        "media_info": {
                            "original_img_url": "https://pbs.twimg.com/media/HOPJVdUb0AEabce.jpg"
                        }
                    },
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        self.context.bot.send_photo.assert_called_once()
        kwargs = self.context.bot.send_photo.call_args[1]
        self.assertEqual(kwargs["chat_id"], 123456)
        self.assertEqual(
            kwargs["photo"], "https://pbs.twimg.com/media/HOPJVdUb0AEabce.jpg"
        )
        self.assertIn("22580: From GPT2 to Kimi3, Explained", kwargs["caption"])
        self.assertIn("Twenty-two thousand five hundred and eighty", kwargs["caption"])
        self.assertIn(
            "https://x.com/waterloo_intern/status/2081762065392541951",
            kwargs["caption"],
        )
        self.context.bot.send_message.assert_not_called()
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_article_with_promotional_tweet_text(self, mock_get):
        self.update.message.text = (
            "https://x.com/reactiverobot/status/2092638003789439075?s=20"
        )

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "2092638003789439075",
                "text": (
                    "Here's my advice for engineers looking to up their design game. "
                    "https://x.com/i/article/2092403772534460416"
                ),
                "url": "https://x.com/reactiverobot/status/2092638003789439075",
                "author": {"screen_name": "reactiverobot", "name": "Reactive Robot"},
                "media": None,
                "article": {
                    "title": "How I Design with AI.",
                    "preview_text": (
                        "As an engineer who is not a designer and hates slop."
                    ),
                    "cover_media": {
                        "media_info": {
                            "original_img_url": "https://pbs.twimg.com/media/HQqK_LMaEAAUXxC.jpg"
                        }
                    },
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        self.context.bot.send_photo.assert_called_once()
        kwargs = self.context.bot.send_photo.call_args.kwargs
        self.assertIn("How I Design with AI.", kwargs["caption"])
        self.assertIn("As an engineer who is not a designer", kwargs["caption"])
        self.assertNotIn("Here's my advice for engineers", kwargs["caption"])
        self.context.bot.send_message.assert_not_called()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_article_sends_cover_and_first_three_media(self, mock_get):
        self.update.message.text = "https://x.com/writer/status/999"

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "text": "https://x.com/i/article/123",
                "url": "https://x.com/writer/status/999",
                "author": {"screen_name": "writer"},
                "media": None,
                "article": {
                    "title": "A visual article",
                    "preview_text": "A short fallback.",
                    "content": {"blocks": [{"type": "unstyled", "text": "The body."}]},
                    "cover_media": {
                        "media_info": {
                            "original_img_url": "https://pbs.twimg.com/cover.jpg"
                        }
                    },
                    "media_entities": [
                        {
                            "type": "apiimage",
                            "media_info": {
                                "original_img_url": f"https://pbs.twimg.com/{i}.jpg"
                            },
                        }
                        for i in range(1, 5)
                    ],
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        self.context.bot.send_media_group.assert_called_once()
        media = self.context.bot.send_media_group.call_args.kwargs["media"]
        self.assertEqual(
            [item.media for item in media],
            [
                "https://pbs.twimg.com/cover.jpg",
                "https://pbs.twimg.com/1.jpg",
                "https://pbs.twimg.com/2.jpg",
                "https://pbs.twimg.com/3.jpg",
            ],
        )
        self.assertIn("+1 media omitted", media[0].caption)
        self.assertIn("The body.", media[0].caption)
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_article_without_cover_sends_text_message(self, mock_get):
        self.update.message.text = (
            "https://x.com/waterloo_intern/status/2081762065392541951"
        )

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "2081762065392541951",
                "text": "",
                "url": "https://x.com/waterloo_intern/status/2081762065392541951",
                "author": {"screen_name": "waterloo_intern", "name": "ali"},
                "media": None,
                "article": {
                    "title": "A cover-less article",
                    "preview_text": "No cover image here.",
                },
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        self.context.bot.send_photo.assert_not_called()
        self.context.bot.send_message.assert_called_once()
        kwargs = self.context.bot.send_message.call_args[1]
        self.assertIn("A cover-less article", kwargs["text"])
        self.assertIn("No cover image here.", kwargs["text"])
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_provider_403_logs_cf_mitigated_tweet_id_and_message(self, mock_get):
        # A Cloudflare-blocked provider failure is high-signal: name the
        # provider, the tweet, the cf-mitigated detail and a short JSON
        # error message, at WARNING level.
        self.update.message.text = "https://x.com/nasa/status/999"
        response = MagicMock(spec=httpx2.Response)
        response.status_code = 403
        response.headers = {"cf-mitigated": "challenge"}
        response.json.return_value = {"code": 403, "message": "RATE_LIMITED " * 30}
        mock_get.return_value = response

        with self.assertLogs("daphne.twitter", level="WARNING") as logs:
            await handle_twitter_links(self.update, self.context)

        failures = [r for r in logs.records if "failed for tweet" in r.getMessage()]
        self.assertEqual(len(failures), 2)  # fxtwitter and vxtwitter
        self.assertTrue(all(r.levelno == logging.WARNING for r in failures))
        for record in failures:
            logged = record.getMessage()
            # matcha surfaces a cf-mitigated header as "cloudflare <value>".
            self.assertIn("cloudflare challenge", logged)
            self.assertIn("999", logged)
            self.assertTrue("fxtwitter" in logged or "vxtwitter" in logged)
            appended = logged.split("; message: ", 1)[1]
            self.assertLessEqual(len(appended), 80)
            self.assertNotIn("  ", appended)  # whitespace collapsed

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_provider_404_logs_info_with_detail(self, mock_get):
        # A 404 is expected fallback behaviour, so it logs at INFO, not WARNING.
        self.update.message.text = "https://x.com/nasa/status/999"
        response = MagicMock(spec=httpx2.Response)
        response.status_code = 404
        response.headers = {"content-type": "application/json"}
        response.json.return_value = {"code": 404, "message": "NOT_FOUND"}
        mock_get.return_value = response

        with self.assertLogs("daphne.twitter", level="INFO") as logs:
            await handle_twitter_links(self.update, self.context)

        failures = [r for r in logs.records if "failed for tweet" in r.getMessage()]
        self.assertEqual(len(failures), 2)
        self.assertTrue(all(r.levelno == logging.INFO for r in failures))
        self.assertIn("HTTP 404", failures[0].getMessage())
        self.assertIn("NOT_FOUND", failures[0].getMessage())
        self.assertIn("999", failures[0].getMessage())

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_status_requests_receive_daphne_user_agent(self, mock_get):
        self.update.message.text = "https://x.com/nasa/status/999"
        response = MagicMock(spec=httpx2.Response)
        response.status_code = 404
        response.headers = {}
        mock_get.return_value = response

        await handle_twitter_links(self.update, self.context)

        self.assertEqual(mock_get.await_count, 2)
        for call in mock_get.await_args_list:
            self.assertEqual(call.kwargs["headers"]["User-Agent"], USER_AGENT)

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_video_selection_delegates_to_matcha_select_video(self, mock_get):
        self.update.message.text = "https://x.com/nasa/status/999"
        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "999",
                "text": "Rocket launch video",
                "author": {"screen_name": "nasa", "name": "NASA"},
                "media": {
                    "photos": [],
                    "videos": [
                        {
                            "url": "https://video.twimg.com/vid/avc1/2160x3840/high.mp4?tag=29",
                            "type": "video",
                            "formats": [
                                {
                                    "url": "https://video.twimg.com/vid/avc1/720x1280/safe.mp4?tag=29",
                                    "container": "mp4",
                                    "codec": "h264",
                                    "bitrate": 1280000,
                                },
                                {
                                    "url": "https://video.twimg.com/vid/avc1/2160x3840/high.mp4?tag=29",
                                    "container": "mp4",
                                    "codec": "h264",
                                    "bitrate": 4000000,
                                },
                            ],
                        }
                    ],
                },
            },
        }
        mock_get.return_value = mock_response

        with patch.object(
            matcha.x, "select_video", side_effect=matcha.x.select_video
        ) as spy:
            await handle_twitter_links(self.update, self.context)

        spy.assert_called_once()
        self.assertEqual(
            self.context.bot.send_video.call_args.kwargs["video"],
            "https://video.twimg.com/vid/avc1/720x1280/safe.mp4?tag=29",
        )

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_article_media_extraction_delegates_to_matcha(self, mock_get):
        self.update.message.text = "https://x.com/writer/status/999"
        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "text": "https://x.com/i/article/123",
                "url": "https://x.com/writer/status/999",
                "author": {"screen_name": "writer"},
                "media": None,
                "article": {
                    "title": "A visual article",
                    "preview_text": "A short fallback.",
                    "cover_media": {
                        "media_info": {
                            "original_img_url": "https://pbs.twimg.com/cover.jpg"
                        }
                    },
                    "media_entities": [
                        {
                            "type": "apiimage",
                            "media_info": {
                                "original_img_url": "https://pbs.twimg.com/1.jpg"
                            },
                        }
                    ],
                },
            },
        }
        mock_get.return_value = mock_response

        with patch.object(
            matcha.x,
            "extract_article_media",
            side_effect=matcha.x.extract_article_media,
        ) as spy:
            await handle_twitter_links(self.update, self.context)

        spy.assert_called()  # cover and inline extraction each consult matcha
        self.assertEqual(spy.call_count, 2)
        media_group = self.context.bot.send_media_group.call_args.kwargs["media"]
        self.assertEqual(
            [item.media for item in media_group],
            ["https://pbs.twimg.com/cover.jpg", "https://pbs.twimg.com/1.jpg"],
        )

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_vxtwitter_fallback_on_fxtwitter_404(self, mock_get):
        self.update.message.text = "https://x.com/teranekos/status/2132090779804037403"

        fx_response = MagicMock(spec=httpx2.Response)
        fx_response.status_code = 404
        fx_response.headers = {}
        fx_response.json.return_value = {
            "code": 404,
            "message": "NOT_FOUND",
            "tweet": None,
        }

        vx_response = MagicMock(spec=httpx2.Response)
        vx_response.status_code = 200
        vx_response.json.return_value = {
            "date": "Sun Dec 13 12:30:28 +0000 2026",
            "media_extended": [
                {
                    "type": "image",
                    "url": "https://pbs.twimg.com/media/HZa1QrGaIAAs3a8.jpg",
                    "size": {"width": 2150, "height": 3035},
                }
            ],
            "possibly_sensitive": True,
            "text": "sensitive post",
            "tweetID": "2132090779804037403",
            "tweetURL": "https://twitter.com/teranekos/status/2132090779804037403",
            "user_name": "Author",
            "user_screen_name": "teranekos",
        }
        mock_get.side_effect = [fx_response, vx_response]

        await handle_twitter_links(self.update, self.context)

        self.assertEqual(mock_get.await_count, 2)
        self.assertIn("api.fxtwitter.com", mock_get.await_args_list[0].args[0])
        self.assertIn("api.vxtwitter.com", mock_get.await_args_list[1].args[0])
        self.context.bot.send_photo.assert_called_once()
        kwargs = self.context.bot.send_photo.call_args.kwargs
        self.assertEqual(
            kwargs["photo"], "https://pbs.twimg.com/media/HZa1QrGaIAAs3a8.jpg"
        )
        self.assertIn("#teranekos", kwargs["caption"])
        self.update.message.delete.assert_called_once()

    @patch("daphne.twitter.logger.warning")
    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_api_404_keeps_original_without_link(
        self, mock_get, mock_log_warn
    ):
        self.update.message.text = "https://x.com/nasa/status/999"

        # API returns 404
        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 404
        mock_response.headers = {}
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        # Says it failed and keeps the original message; no FxTwitter link
        self.context.bot.send_message.assert_called_once()
        sent = self.context.bot.send_message.await_args.kwargs["text"]
        self.assertIn(X_RESOLVE_FAILED_TEXT, sent)
        self.assertNotIn("fxtwitter", sent)
        self.update.message.delete.assert_not_called()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_handle_api_exception_keeps_original_without_link(self, mock_get):
        self.update.message.text = "https://x.com/nasa/status/999"

        # API raises connection error
        mock_get.side_effect = httpx2.RequestError("Connection failed")

        await handle_twitter_links(self.update, self.context)

        # Says it failed and keeps the original message; no FxTwitter link
        self.context.bot.send_message.assert_called_once()
        sent = self.context.bot.send_message.await_args.kwargs["text"]
        self.assertIn(X_RESOLVE_FAILED_TEXT, sent)
        self.assertNotIn("fxtwitter", sent)
        self.update.message.delete.assert_not_called()

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_reply_prevents_message_deletion(self, mock_get):
        self.update.message.text = "https://x.com/jack/status/20"
        self.update.message.reply_to_message = MagicMock()  # This message is a reply

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "20",
                "text": "No media tweet",
                "author": {"screen_name": "jack", "name": "jack"},
                "media": {},
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        self.context.bot.send_message.assert_called_once()
        self.update.message.delete.assert_not_called()  # delete must not be called

    @patch("daphne.twitter.httpx2.AsyncClient.get")
    async def test_topic_message_prevents_message_deletion(self, mock_get):
        self.update.message.text = "https://x.com/jack/status/20"
        self.update.message.is_topic_message = True  # This is a topic message

        mock_response = MagicMock(spec=httpx2.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "code": 200,
            "tweet": {
                "id": "20",
                "text": "No media tweet",
                "author": {"screen_name": "jack", "name": "jack"},
                "media": {},
            },
        }
        mock_get.return_value = mock_response

        await handle_twitter_links(self.update, self.context)

        self.context.bot.send_message.assert_called_once()
        self.update.message.delete.assert_not_called()  # delete must not be called


class TestCaptionHashtagDedupe(unittest.TestCase):
    def test_hashtag_shown_on_the_tag_line_is_dropped_from_the_text(self):
        caption = build_caption(
            "Look at this #NASA shot", "https://x.com/nasa/status/1", None, "nasa"
        )
        self.assertEqual(caption.count("#nasa"), 1)
        self.assertNotIn("#NASA", caption)
        self.assertIn("Look at this shot", caption)

    def test_links_are_kept_whole_even_with_a_fragment(self):
        text = "Read https://example.com/page#section and #space"
        self.assertEqual(
            without_tagged_hashtags(text, ["space"]),
            "Read https://example.com/page#section and",
        )

    def test_a_hashtag_joined_to_a_word_leaves_no_stray_space(self):
        self.assertEqual(without_tagged_hashtags("word #tag.", ["tag"]), "word.")

    def test_a_line_of_only_shown_hashtags_is_removed_and_blank_lines_stay(self):
        self.assertEqual(
            without_tagged_hashtags("para one #x\n\npara two", ["x"]),
            "para one\n\npara two",
        )
        self.assertEqual(without_tagged_hashtags("#a\n#b", ["a", "b"]), "")

    def test_a_fragment_inside_a_link_is_not_a_tag(self):
        self.assertEqual(
            extract_hashtags("see https://x.com/a#frag and #real"), ["real"]
        )

    def test_hashtags_not_on_the_tag_line_stay_in_the_text(self):
        self.assertEqual(without_tagged_hashtags("a #keep b", ["twitter"]), "a #keep b")


if __name__ == "__main__":
    unittest.main()


class TestTwitterFailureReply(unittest.IsolatedAsyncioTestCase):
    async def test_failed_failure_reply_does_not_crash_and_sets_the_reaction(self):
        update = MagicMock()
        update.message = MagicMock()
        update.message.chat_id = 123456
        update.message.reply_to_message = None
        update.message.is_topic_message = False
        update.message.text = "https://x.com/nasa/status/999"
        update.message.delete = AsyncMock()
        update.effective_user = MagicMock(username="u", full_name="U")
        context = MagicMock()
        context.bot.send_message = AsyncMock(side_effect=RuntimeError("telegram down"))

        response = MagicMock(spec=httpx2.Response)
        response.status_code = 404
        response.headers = {}
        with (
            patch(
                "daphne.twitter.httpx2.AsyncClient.get",
                AsyncMock(return_value=response),
            ),
            patch("daphne.bot.set_reaction", new=AsyncMock()) as react,
        ):
            await handle_twitter_links(update, context)

        react.assert_awaited_once()
        self.assertEqual(react.await_args.args[1], "😢")
        update.message.delete.assert_not_called()

    def test_long_tweet_caption_is_truncated_at_700_and_expandable(self):
        caption = build_caption("x" * 750, "https://x.com/nasa/status/1", None, "nasa")
        self.assertIn(f"<blockquote expandable>{'x' * 700}...</blockquote>", caption)
        self.assertNotIn("x" * 701, caption)

    def test_article_caption_always_wraps_preview_in_expandable_blockquote(self):
        from daphne.twitter import build_article_caption

        caption = build_article_caption(
            "Title",
            "Short article preview.",
            "https://x.com/nasa/status/1",
            None,
            "nasa",
        )
        self.assertIn(
            "<blockquote expandable>Short article preview.</blockquote>", caption
        )
