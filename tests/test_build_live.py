import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_live as bl


class ClassificationTests(unittest.TestCase):
    def test_cctv_variants(self):
        cases = [
            ("CCTV1", "央视", "央视频道", "CCTV-1 综合"),
            ("CCTV-1 综合HD", "央视", "央视频道", "CCTV-1 综合"),
            ("CCTV-1 综合 港澳版", "央视", "央视频道", "CCTV-1 综合"),
            ("CCTV-17 农村农业", "央视", "央视频道", "CCTV-17 农业农村"),
            ("CCTV-17 农业农村 农村农业", "央视", "央视频道", "CCTV-17 农业农村"),
            ("CCTV 5+ 体育赛事「Relay」", "中國Relay", "央视频道", "CCTV-5+ 体育赛事"),
            ("CCTV-4K", "4K专区", "央视频道", "CCTV-4K 超高清"),
            ("CCTV-4 欧洲", "央视", "央视频道", "CCTV-4 欧洲"),
            ("CCTV风云足球", "央视频道", "央视频道", "CCTV 风云足球"),
        ]
        for name, group, category, canonical in cases:
            with self.subTest(name=name):
                self.assertEqual(bl.classify(name, group), category)
                self.assertEqual(bl.canonical_name(name, category), canonical)

    def test_cetv_cgtn_excluded(self):
        cases = [
            ("CETV-01", "科教频道"),
            ("CETV-1 综合教育", "央视"),
            ("CGTN法语", "CGTN"),
            ("CGTN", "央视"),
        ]
        for name, group in cases:
            with self.subTest(name=name):
                self.assertIsNone(bl.classify(name, group))

    def test_foreign_channels_excluded(self):
        cases = [
            ("Disney International", "少儿频道"),
            ("Nick Jr. 兒童頻道", "少儿频道"),
            ("BBC Earth", "港台频道"),
            ("AMC电影台", "电影频道"),
            ("DAZN 1", "体育频道"),
            ("ムビドラTV (映画)", "电影频道"),
        ]
        for name, group in cases:
            with self.subTest(name=name):
                self.assertIsNone(bl.classify(name, group))
        self.assertEqual(bl.classify("优漫卡通", "少儿频道"), "少儿动漫")
        self.assertEqual(bl.classify("TVB Plus", "港台频道"), "港澳台")
        self.assertEqual(bl.classify("CATCHPLAY电影台", "电影频道"), "电影轮播")
        self.assertEqual(bl.classify("YBTV-1", "地方频道"), "地方频道")

    def test_requested_groups(self):
        cases = [
            ("湖南卫视4K", "卫视频道", "卫视频道", "湖南卫视 4K"),
            ("翡翠台", "港台频道", "港澳台", "翡翠台"),
            ("卡酷动画", "少儿频道", "少儿动漫", "卡酷动画"),
            ("广东体育", "广东频道", "体育频道", "广东体育"),
            ("庆余年", "电视剧频道", "影视剧场", "庆余年"),
            ("逃学威龙", "电影频道", "电影轮播", "逃学威龙"),
            ("周星驰专场", "影视频道", "明星剧场", "周星驰电影"),
            ("鹿鼎记-周星驰版", "轮播", "影视剧场", "鹿鼎记"),
            ("东森幼幼", "台湾频道", "少儿动漫", "东森幼幼"),
            ("纬来体育", "台湾频道", "体育频道", "纬来体育"),
            ("凤凰电影", "电影频道", "电影轮播", "凤凰电影"),
            ("东阳影视生活", "电影频道", "地方频道", "东阳影视生活"),
            ("哈尔滨影视", "电影频道", "地方频道", "哈尔滨影视"),
            ("牛叔说电影", "原创IP", "电影解说", "牛叔说电影"),
            ("漫威「解说」", "•影视「轮播」", "电影解说", "漫威解说"),
            ("越哥说电影2", "一起看", "电影解说", "越哥说电影"),
            ("电影•1解说", "YY轮播", "电影解说", "电影解说"),
            ("电影最TOP2", "一起看", "电影解说", "电影最TOP"),
            ("一诺台球解说", "体育频道", "体育频道", "一诺台球解说"),
            ("普通主播", "虎牙直播", None, None),
        ]
        for name, group, category, canonical in cases:
            with self.subTest(name=name):
                self.assertEqual(bl.classify(name, group), category)
                if category:
                    self.assertEqual(bl.canonical_name(name, category), canonical)

    def test_short_title_does_not_overmatch(self):
        self.assertFalse(bl.contains_series_title("街头狂飙"))
        self.assertTrue(bl.contains_series_title("狂飙"))
        self.assertFalse(bl.contains_series_title("林间潜伏"))
        self.assertTrue(bl.contains_series_title("潜伏"))


class ParserTests(unittest.TestCase):
    def _source(self):
        return bl.Source(index=0, name="test", url="https://example.invalid/list.m3u")

    def test_parse_m3u_with_commas_in_logo(self):
        text = (
            '#EXTM3U\n'
            '#EXTINF:-1 tvg-logo="https://example.com/a.jpg?w=400,h=500" '
            'group-title="央视",CCTV1\n'
            "http://example.com/cctv1.m3u8\n"
        )
        entries = bl.parse_playlist(text, self._source(), 0)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].name, "CCTV1")
        self.assertEqual(entries[0].group, "央视")

    def test_parse_txt_genre(self):
        text = (
            "央视,#genre#\n"
            "CCTV1,http://example.com/cctv1.m3u8\n"
            "CCTV2,http://example.com/cctv2.m3u8\n"
            "卫视,#genre#\n"
            "湖南卫视,http://example.com/hunan.m3u8\n"
        )
        entries = bl.parse_playlist(text, self._source(), 0)
        self.assertEqual([e.name for e in entries], ["CCTV1", "CCTV2", "湖南卫视"])
        self.assertEqual([e.group for e in entries], ["央视", "央视", "卫视"])


class RenderTests(unittest.TestCase):
    def test_star_numbering(self):
        source = bl.Source(index=0, name="test", url="https://example.invalid/list.m3u")
        entries = [
            bl.Entry("周星驰电影", "http://example.com/1.m3u8", "电影频道", source, order=0),
            bl.Entry("周星驰专场", "http://example.com/2.m3u8", "影视频道", source, order=1),
            bl.Entry("CCTV1", "http://example.com/cctv1.m3u8", "央视", source, order=2),
            bl.Entry("CCTV1", "http://example.com/cctv2.m3u8", "央视", source, order=3),
        ]
        grouped = bl.collect_channels(entries, max_lines=6)
        text, stats = bl.render_m3u(grouped, bl.DEFAULT_EPG)
        self.assertIn("周星驰电影一", text)
        self.assertIn("周星驰电影二", text)
        self.assertIn("CCTV-1 综合 (线路1)", text)
        self.assertIn("CCTV-1 综合 (线路2)", text)
        self.assertEqual(stats["明星剧场"][0], 1)
        self.assertEqual(stats["央视频道"][0], 1)

    def test_category_order(self):
        self.assertEqual(
            bl.CATEGORY_ORDER,
            [
                "央视频道",
                "卫视频道",
                "地方频道",
                "港澳台",
                "少儿动漫",
                "体育频道",
                "影视剧场",
                "电影轮播",
                "电影解说",
                "明星剧场",
            ],
        )

    def test_satellite_4k_first(self):
        ordered = bl.order_channels(
            "卫视频道",
            ["湖南卫视", "北京卫视 4K", "东方卫视", "江苏卫视 4K"],
        )
        self.assertEqual(
            ordered,
            ["北京卫视 4K", "江苏卫视 4K", "东方卫视", "湖南卫视"],
        )


if __name__ == "__main__":
    unittest.main()
