import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from daphne import booru
from daphne.booru import contains_booru_link, extract_booru_url, handle_booru_links


class _Slot:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class TestBooruLinks(unittest.TestCase):
    def test_single_post_urls_are_recognised_on_every_site(self):
        for url in (
            "https://yande.re/post/show/1234",
            "https://konachan.com/post/show/99",
            "https://konachan.net/post/show/99",
            "https://lolibooru.moe/post/show/5",
            "https://danbooru.donmai.us/posts/7654321",
        ):
            with self.subTest(url=url):
                self.assertEqual(extract_booru_url(f"look {url}!"), url)

    def test_tag_and_search_pages_are_not_converted(self):
        for url in (
            "https://yande.re/post?tags=cat",
            "https://danbooru.donmai.us/posts?tags=cat",
            "https://konachan.com/post/popular_recent",
            "https://example.com/post/show/1",
        ):
            with self.subTest(url=url):
                self.assertFalse(contains_booru_link(url))

    def test_site_label_names_the_host(self):
        self.assertEqual(booru._site_label("https://yande.re/post/show/1"), "Yande")
        self.assertEqual(
            booru._site_label("https://danbooru.donmai.us/posts/1"), "Danbooru"
        )


class TestBooruHandler(unittest.IsolatedAsyncioTestCase):
    def _update(self, text):
        update = MagicMock()
        update.message.text = text
        update.message.chat_id = 42
        update.message.reply_text = AsyncMock()
        update.message.delete = AsyncMock()
        update.message.reply_to_message = None
        update.message.is_topic_message = False
        update.effective_user = None
        context = MagicMock()
        context.bot.send_media_group = AsyncMock()
        context.bot.send_photo = AsyncMock()
        context.bot.send_document = AsyncMock()
        return update, context

    async def test_several_images_go_out_as_one_media_group(self):
        update, context = self._update("https://yande.re/post/show/1")
        images = [(b"a" * 10, "1_a.jpg"), (b"b" * 10, "1_b.png")]
        with (
            patch("daphne.booru._download_images", return_value=(images, False)),
            patch("daphne.bot.download_slot", return_value=_Slot()),
            patch("daphne.bot.set_reaction", new=AsyncMock()),
        ):
            await handle_booru_links(update, context)
        context.bot.send_media_group.assert_awaited_once()
        media = context.bot.send_media_group.call_args.kwargs["media"]
        self.assertEqual(len(media), 2)
        self.assertIn("Source (Yande)", media[0].caption)
        self.assertIsNone(media[1].caption)
        update.message.delete.assert_awaited_once()

    async def test_an_oversized_image_is_sent_as_a_document(self):
        update, context = self._update("https://danbooru.donmai.us/posts/9")
        big = (b"x" * (booru.PHOTO_LIMIT_BYTES + 1), "9_big.png")
        with (
            patch("daphne.booru._download_images", return_value=([big], False)),
            patch("daphne.bot.download_slot", return_value=_Slot()),
            patch("daphne.bot.set_reaction", new=AsyncMock()),
        ):
            await handle_booru_links(update, context)
        context.bot.send_document.assert_awaited_once()
        context.bot.send_photo.assert_not_called()

    async def test_no_images_replies_and_marks_the_failure(self):
        update, context = self._update("https://konachan.com/post/show/3")
        with (
            patch("daphne.booru._download_images", return_value=([], False)),
            patch("daphne.bot.download_slot", return_value=_Slot()),
            patch("daphne.bot.set_reaction", new=AsyncMock()) as set_reaction,
        ):
            await handle_booru_links(update, context)
        set_reaction.assert_awaited_once_with(update.message, "😢")
        self.assertIn(
            "could not be downloaded", update.message.reply_text.call_args[0][0]
        )
        update.message.delete.assert_not_awaited()

    async def test_nsfw_booru_threads_has_spoiler_to_send_photo(self):
        update, context = self._update("https://konachan.net/post/show/7")
        with (
            patch(
                "daphne.booru._download_images",
                return_value=([(b"a" * 10, "7.jpg")], True),
            ),
            patch("daphne.bot.download_slot", return_value=_Slot()),
            patch("daphne.bot.set_reaction", new=AsyncMock()),
        ):
            await handle_booru_links(update, context)
        context.bot.send_photo.assert_awaited_once()
        self.assertTrue(context.bot.send_photo.await_args.kwargs["has_spoiler"])


class TestBooruDownload(unittest.TestCase):
    def test_images_are_read_from_gallery_dl_output(self):
        def fake_download(url, out_dir, extra_args=()):
            for name in ("1_p0.jpg", "1_p1.jpg"):
                with open(os.path.join(out_dir, name), "wb") as handle:
                    handle.write(name.encode())
            return [os.path.join(out_dir, n) for n in ("1_p0.jpg", "1_p1.jpg")]

        with patch("daphne.booru.download_gallery", side_effect=fake_download):
            images, has_spoiler = booru._download_images("https://yande.re/post/show/1")
        self.assertEqual(images, [(b"1_p0.jpg", "1_p0.jpg"), (b"1_p1.jpg", "1_p1.jpg")])
        self.assertFalse(has_spoiler)


class TestBooruGuard(unittest.TestCase):
    def test_the_downloader_refuses_tag_pages(self):
        with (
            patch("daphne.booru.download_gallery") as download,
            self.assertRaises(ValueError),
        ):
            booru._download_images("https://yande.re/post?tags=cat")
        download.assert_not_called()


class TestBooruFallbacks(unittest.IsolatedAsyncioTestCase):
    def _update(self):
        update = MagicMock()
        update.message.text = "https://yande.re/post/show/5"
        update.message.chat_id = 42
        update.message.reply_text = AsyncMock()
        update.message.delete = AsyncMock()
        update.message.reply_to_message = None
        update.message.is_topic_message = False
        update.effective_user = None
        context = MagicMock()
        context.bot.send_media_group = AsyncMock()
        context.bot.send_photo = AsyncMock(side_effect=Exception("dimensions"))
        context.bot.send_document = AsyncMock()
        return update, context

    async def test_a_refused_photo_is_sent_as_a_document(self):
        update, context = self._update()
        with (
            patch(
                "daphne.booru._download_images",
                return_value=([(b"p" * 5, "5.png")], False),
            ),
            patch("daphne.bot.download_slot", return_value=_Slot()),
            patch("daphne.bot.set_reaction", new=AsyncMock()),
        ):
            await handle_booru_links(update, context)
        context.bot.send_document.assert_awaited_once()
        update.message.delete.assert_awaited_once()

    async def test_a_refused_media_group_falls_back_to_one_by_one(self):
        update, context = self._update()
        context.bot.send_media_group = AsyncMock(side_effect=Exception("aspect"))
        images = [(b"a" * 5, "1.png"), (b"b" * 5, "2.png")]
        with (
            patch("daphne.booru._download_images", return_value=(images, False)),
            patch("daphne.bot.download_slot", return_value=_Slot()),
            patch("daphne.bot.set_reaction", new=AsyncMock()),
        ):
            await handle_booru_links(update, context)
        self.assertEqual(context.bot.send_document.await_count, 2)
        first_caption = context.bot.send_document.call_args_list[0].kwargs["caption"]
        self.assertIn("Source (Yande)", first_caption)
        self.assertIsNone(context.bot.send_document.call_args_list[1].kwargs["caption"])

    def test_a_schemeless_post_link_reaches_the_router_as_a_booru_link(self):
        from daphne.bot import preprocess_text_links

        self.assertTrue(
            contains_booru_link(preprocess_text_links("see yande.re/post/show/12"))
        )


class TestKonachanNet(unittest.TestCase):
    def _client(self, posts, image=b"img", image_url=None):
        import httpx2 as _httpx2

        def handler(request):
            if request.url.path == "/post.json":
                return _httpx2.Response(200, json=posts)
            return _httpx2.Response(200, content=image)

        return _httpx2.Client(transport=_httpx2.MockTransport(handler))

    def test_single_post_is_fetched_from_the_site_api(self):
        posts = [
            {
                "id": 7,
                "rating": "s",
                "file_url": "//konachan.net/image/abc/Konachan.com%20-%207%20x.jpg",
            }
        ]
        images, has_spoiler = booru._direct_moebooru_images(
            "konachan.net", "7", client=self._client(posts)
        )
        self.assertEqual(images, [(b"img", "Konachan.com - 7 x.jpg")])
        self.assertFalse(has_spoiler)

    def test_nsfw_ratings_set_has_spoiler(self):
        for rating, expected in (("e", True), ("q", True), ("s", False), (None, False)):
            posts = [
                {
                    "id": 7,
                    "rating": rating,
                    "file_url": "//konachan.net/image/abc/Konachan.com%20-%207%20x.jpg",
                }
            ]
            images, has_spoiler = booru._direct_moebooru_images(
                "konachan.net", "7", client=self._client(posts)
            )
            self.assertEqual(images, [(b"img", "Konachan.com - 7 x.jpg")])
            self.assertEqual(has_spoiler, expected, f"rating={rating!r}")

    def test_an_image_from_another_host_is_refused(self):
        posts = [{"id": 7, "file_url": "https://evil.example/x.jpg"}]
        with self.assertRaises(ValueError):
            booru._direct_moebooru_images(
                "konachan.net", "7", client=self._client(posts)
            )

    def test_a_missing_post_gives_no_images(self):
        self.assertEqual(
            booru._direct_moebooru_images("konachan.net", "7", client=self._client([])),
            ([], False),
        )

    def test_konachan_net_links_skip_gallery_dl(self):
        with (
            patch(
                "daphne.booru._direct_moebooru_images",
                return_value=([(b"x", "x.jpg")], True),
            ) as direct,
            patch("daphne.booru.download_gallery") as gallery,
        ):
            self.assertEqual(
                booru._download_images("https://konachan.net/post/show/7"),
                ([(b"x", "x.jpg")], True),
            )
        direct.assert_called_once_with("konachan.net", "7")
        gallery.assert_not_called()


if __name__ == "__main__":
    unittest.main()
