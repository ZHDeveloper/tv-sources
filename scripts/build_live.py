#!/usr/bin/env python3
"""Build live/live.m3u from live/upstream.json.

The script fetches every upstream playlist (M3U or comma-separated TXT),
normalizes channel names, keeps only the nine requested groups, and writes
live/live.m3u.  Multiple streams for the same channel are kept and numbered
as separate lines.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import os
import re
import ssl
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


CATEGORY_ORDER = [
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
]

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)

DEFAULT_EPG = "http://epg.51zmt.top:8000/api/diyp/?ch={name}&date={date}"


# ---------------------------------------------------------------------------
# Text normalization
# ---------------------------------------------------------------------------


TRAD_TO_SIMP = str.maketrans(
    {
        "視": "视",
        "聞": "闻",
        "電": "电",
        "劇": "剧",
        "綜": "综",
        "藝": "艺",
        "體": "体",
        "籃": "篮",
        "動": "动",
        "畫": "画",
        "兒": "儿",
        "樂": "乐",
        "灣": "湾",
        "臺": "台",
        "東": "东",
        "龍": "龙",
        "華": "华",
        "衛": "卫",
        "鳳": "凤",
        "資": "资",
        "訊": "讯",
        "線": "线",
        "無": "无",
        "網": "网",
        "際": "际",
        "國": "国",
        "廣": "广",
        "場": "场",
        "廳": "厅",
        "業": "业",
        "財": "财",
        "經": "经",
        "濟": "济",
        "幣": "币",
        "銀": "银",
        "亞": "亚",
        "歐": "欧",
        "韓": "韩",
        "麗": "丽",
        "時": "时",
        "裝": "装",
        "遊": "游",
        "戲": "戏",
        "寶": "宝",
        "貝": "贝",
        "釵": "钗",
        "傳": "传",
        "記": "记",
        "錄": "录",
        "紀": "纪",
        "開": "开",
        "關": "关",
        "閉": "闭",
        "門": "门",
        "問": "问",
        "題": "题",
        "語": "语",
        "讀": "读",
        "書": "书",
        "學": "学",
        "園": "园",
        "圖": "图",
        "館": "馆",
        "萬": "万",
        "與": "与",
        "為": "为",
        "這": "这",
        "個": "个",
        "們": "们",
        "來": "来",
        "說": "说",
        "對": "对",
        "於": "于",
        "還": "还",
        "進": "进",
        "過": "过",
        "發": "发",
        "現": "现",
        "點": "点",
        "總": "总",
        "結": "结",
        "統": "统",
        "節": "节",
        "組": "组",
        "織": "织",
        "級": "级",
        "給": "给",
        "帶": "带",
        "領": "领",
        "導": "导",
        "歡": "欢",
        "聲": "声",
        "響": "响",
        "聽": "听",
        "講": "讲",
        "話": "话",
        "譯": "译",
        "製": "制",
        "戰": "战",
        "鬥": "斗",
        "擊": "击",
        "殺": "杀",
        "劍": "剑",
        "俠": "侠",
        "將": "将",
        "軍": "军",
        "師": "师",
        "隊": "队",
        "員": "员",
        "會": "会",
        "議": "议",
        "選": "选",
        "舉": "举",
        "壇": "坛",
        "產": "产",
        "稱": "称",
        "類": "类",
        "別": "别",
        "區": "区",
        "縣": "县",
        "鎮": "镇",
        "鄉": "乡",
        "陽": "阳",
        "陰": "阴",
        "雲": "云",
        "豐": "丰",
        "興": "兴",
        "寧": "宁",
        "遼": "辽",
        "廣": "广",
        "蘇": "苏",
        "浙": "浙",
        "閩": "闽",
        "贛": "赣",
        "魯": "鲁",
        "豫": "豫",
        "鄂": "鄂",
        "湘": "湘",
        "粵": "粤",
        "桂": "桂",
        "瓊": "琼",
        "川": "川",
        "貴": "贵",
        "滇": "滇",
        "陝": "陕",
        "甘": "甘",
        "青": "青",
        "蒙": "蒙",
        "藏": "藏",
        "疆": "疆",
        "蘇": "苏",
    }
)


def clean_text(value: str) -> str:
    value = html.unescape(value or "")
    value = unicodedata.normalize("NFKC", value)
    value = value.replace("\ufeff", "").replace("\u200b", "").replace("\u3000", " ")
    value = value.replace("＋", "+")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def simplified(value: str) -> str:
    return clean_text(value).translate(TRAD_TO_SIMP)


def match_key(value: str) -> str:
    """A compact key used for matching, not for display."""
    value = simplified(value)
    value = value.lower()
    value = value.replace("+", "plus")
    value = re.sub(r"\bhd\b|高清|超清|蓝光|uhd", "", value, flags=re.IGNORECASE)
    value = re.sub(r"(?<![a-z0-9])4k(?![a-z0-9])|(?<![a-z0-9])8k(?![a-z0-9])", "", value, flags=re.IGNORECASE)
    value = re.sub(r"[\s\-_—–·•.()（）\[\]【】「」]+", "", value)
    return value


def strip_decorations(value: str) -> str:
    value = clean_text(value)
    value = re.sub(r"^(?:NewTV|NEWTV|newtv)\s*", "", value)
    value = re.sub(r"^(?:iHOT|IHOT|ihot)\s*", "", value)
    value = re.sub(r"[（(]\s*线路\s*\d+\s*[)）]", "", value, flags=re.IGNORECASE)
    value = re.sub(r"(?<=[\u4e00-\u9fff])\s*线路\s*\d+\s*$", "", value)
    value = re.sub(r"「[^」]*」", "", value)
    value = re.sub(r"\[[^\]]*\]", "", value)
    value = re.sub(r"【([^】]*)】", r"\1", value)
    value = re.sub(r"[（(](?:斗鱼|虎牙|B站|咪咕|移动|电信|联通|备用|网友|官方|回看)[)）]", "", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip(" -_|")


MOVIE_COMMENTARY_KEYWORDS = [
    "电影解说",
    "影视解说",
    "解说电影",
    "解说影视",
    "说电影",
    "电影说",
    "讲电影",
    "看电影",
    "电影剪辑",
    "影视剪辑",
    "影评",
    "电影盘点",
    "盘点电影",
    "说大片",
    "毒舌电影",
    "谷阿莫",
    "木鱼水心",
    "电影最top",
    "瞎看什么",
    "小片片说大片",
]

COMMENTARY_CONTENT_WORDS = [
    "电影",
    "影视",
    "美剧",
    "英剧",
    "韩剧",
    "日剧",
    "漫威",
    "动漫",
    "漫画",
    "剧集",
    "短片",
    "大片",
    "龙珠",
    "火影",
    "海贼",
    "柯南",
]


def is_movie_commentary_name(value: str) -> bool:
    """Return True for movie/TV commentary channels (电影解说)."""
    for candidate in (value, strip_decorations(value)):
        key = match_key(candidate)
        if not key:
            continue
        if any(match_key(word) in key for word in MOVIE_COMMENTARY_KEYWORDS):
            return True
        if "解说" in key and any(
            match_key(word) in key for word in COMMENTARY_CONTENT_WORDS
        ):
            return True
    return False


def is_noise_name(value: str) -> bool:
    key = match_key(value)
    if not key:
        return True
    if is_movie_commentary_name(value):
        return False
    noise = {
        "更新时间",
        "列表更新时间",
        "官网地址",
        "支持作者",
        "免费订阅",
        "维护时间",
        "提示",
        "解说",
        "yy用户",
    }
    if key in noise:
        return True
    if "官网" in key and ("http" in key or ".com" in key or ".net" in key):
        return True
    if "免费订阅" in key or "维护时间" in key or "更新时间" in key:
        return True
    if any(
        word in key
        for word in [
            "说电影",
            "电影解说",
            "影视解说",
            "影评",
            "盘点",
            "剪辑",
            "纪录片",
            "紀錄片",
            "专题片",
            "專題片",
            "百家讲坛",
            "百家講壇",
            "搞笑视频",
            "搞笑視頻",
            "沙雕",
            "半岛电视",
            "半島電視",
            "al jazeera",
        ]
    ):
        return True
    if clean_text(value).upper().strip() == "CCTV":
        return True
    if re.match(r"^(咪视界|咪視界|百视通|至臻视界|至臻視界|咪咕直播)\d*", key):
        return True
    if key in {"淘娱乐", "淘綜藝", "淘综艺", "看天下", "精品记录"}:
        return True
    return False


# Known overseas broadcasters / brands.  Localised Chinese names are included
# where the brand itself is foreign (e.g. 尼克儿童, CN卡通).
FOREIGN_CHANNEL_KEYWORDS = [
    "disney",
    "迪士尼",
    "迪斯尼",
    "nick",
    "nickelodeon",
    "nicktoons",
    "pbs",
    "cn 卡通",
    "cn卡通",
    "cartoon network",
    "dreamworks",
    "梦工厂",
    "夢工廠",
    "lego",
    "乐高",
    "樂高",
    "banijay",
    "mr bean",
    "mr. bean",
    "teletubbies",
    "天线宝宝",
    "天線寶寶",
    "baby tv",
    "babytv",
    "zoo moo",
    "toongoggles",
    "tvo",
    "kika",
    "minika",
    "trt",
    "persiana",
    "sat 7",
    "taha",
    "xtrema",
    "kartoon",
    "moonbug",
    "groovia",
    "kidsflix",
    "funbox",
    "camp spoopy",
    "skwad",
    "ryzhiy",
    "unique tv",
    "zb cartoon",
    "super kids",
    "bbc",
    "cnn",
    "nhk",
    "dw",
    "france 24",
    "france24",
    "bloomberg",
    "cnbc",
    "tv5monde",
    "abc australia",
    "daystar",
    "al jazeera",
    "sky",
    "dazn",
    "bein",
    "espn",
    "fox sports",
    "nbc sports",
    "cbs sports",
    "tnt sports",
    "sony sports",
    "star sports",
    "eleven",
    "trace sport",
    "fight network",
    "tennis channel",
    "pga",
    "nhl",
    "nfl",
    "mlb",
    "ufc",
    "wwe",
    "fifa",
    "red bull",
    "stadium",
    "sportsgrid",
    "goal tv",
    "cricket",
    "oman sports",
    "turkmenistan",
    "arryadia",
    "rmtv",
    "mtrspt",
    "bek tv",
    "africa 24",
    "sportitalia",
    "prima sport",
    "setanta",
    "viju",
    "win+",
    "swerva",
    "more then sports",
    "horse & country",
    "30a golf",
    "30a tv",
    "mtv",
    "hbo",
    "cinemax",
    "amc",
    "showtime",
    "starz",
    "universal",
    "paramount",
    "sony max",
    "star maa",
    "colors cineplex",
    "b4u",
    "bollywood",
    "pitaara",
    "rodnoe kino",
    "moviesphere",
    "my time movie",
    "my cinema europe",
    "cinema world",
    "cinemaworld",
    "wedotv",
    "outersphere",
    "cine romantico",
    "hallmark",
    "studio",
    "htvc",
    "sl 1",
    "my cinema",
    "astro",
    "kmtv",
    "arirang",
    "tvn",
    "mezzo",
    "trace urban",
    "rock action",
    "rock extreme",
    "rock entertainment",
    "love nature",
    "global trekker",
    "kix",
    "thrill",
    "docsville",
    "pulse documentaries",
    "outtv",
    "classica",
    "luxe tv",
    "pet club",
    "concerto",
    "inultra",
    "ebs",
]


def _keyword_matches(value: str, keyword: str) -> bool:
    if all(ord(char) < 128 for char in keyword):
        return re.search(
            r"(?<![a-z0-9])" + re.escape(keyword) + r"(?![a-z0-9])", value
        ) is not None
    return keyword in value


def is_foreign_channel(name: str, group: str) -> bool:
    """Return True for overseas channels that should not be output."""
    value = simplified(name).lower()
    if any(_keyword_matches(value, keyword) for keyword in FOREIGN_CHANNEL_KEYWORDS):
        return True
    # Non-CJK scripts (Japanese kana, Hangul, Cyrillic, Arabic, Thai) indicate
    # an overseas feed even when the channel name also contains a few hanzi.
    if re.search(r"[\u3040-\u30ff\uac00-\ud7af\u0400-\u04ff\u0600-\u06ff\u0e00-\u0e7f]", value):
        return True
    # Chinese names are treated as domestic unless a foreign brand matched above.
    if any("\u4e00" <= char <= "\u9fff" for char in value):
        return False
    # Latin-only names from Hong Kong / Macau / Taiwan and domestic channels.
    domestic_prefixes = [
        "cctv",
        "tvb",
        "tvbs",
        "rthk",
        "rhk",
        "viutv",
        "viu",
        "hoy",
        "mytv",
        "now",
    ]
    if group == "港澳台":
        domestic_prefixes += ["momo", "mnews", "titv", "ch5", "ch8", "chu", "j2", "super"]
    if group == "地方频道":
        domestic_prefixes += ["ybtv"]
    return not any(value.startswith(prefix) for prefix in domestic_prefixes)


# ---------------------------------------------------------------------------
# Channel-name canonicalisation
# ---------------------------------------------------------------------------


CCTV_STANDARD = {
    "1": "CCTV-1 综合",
    "2": "CCTV-2 财经",
    "3": "CCTV-3 综艺",
    "4": "CCTV-4 中文国际",
    "5": "CCTV-5 体育",
    "6": "CCTV-6 电影",
    "7": "CCTV-7 国防军事",
    "8": "CCTV-8 电视剧",
    "9": "CCTV-9 纪录",
    "10": "CCTV-10 科教",
    "11": "CCTV-11 戏曲",
    "12": "CCTV-12 社会与法",
    "13": "CCTV-13 新闻",
    "14": "CCTV-14 少儿",
    "15": "CCTV-15 音乐",
    "16": "CCTV-16 奥林匹克",
    "17": "CCTV-17 农业农村",
}

CCTV_PAY = {
    "文化精品": "CCTV 文化精品",
    "央视文化精品": "CCTV 文化精品",
    "央视台球": "CCTV 台球",
    "央视高网": "CCTV 高尔夫网球",
    "风云音乐": "CCTV 风云音乐",
    "第一剧场": "CCTV 第一剧场",
    "风云剧场": "CCTV 风云剧场",
    "怀旧剧场": "CCTV 怀旧剧场",
    "女性时尚": "CCTV 女性时尚",
    "高尔夫网球": "CCTV 高尔夫网球",
    "风云足球": "CCTV 风云足球",
    "电视指南": "CCTV 电视指南",
    "世界地理": "CCTV 世界地理",
    "兵器科技": "CCTV 兵器科技",
    "卫生健康": "CCTV 卫生健康",
    "中学生": "CCTV 中学生",
    "发现之旅": "CCTV 发现之旅",
    "老故事": "CCTV 老故事",
}

CETV_STANDARD = {
    "1": "CETV-1 综合教育",
    "2": "CETV-2 空中课堂",
    "3": "CETV-3 教育服务",
    "4": "CETV-4 职业教育",
}

CGTN_STANDARD = {
    "": "CGTN 英语",
    "英语": "CGTN 英语",
    "纪录": "CGTN 纪录",
    "记录": "CGTN 纪录",
    "外语纪录": "CGTN 纪录",
    "documentary": "CGTN 纪录",
    "法语": "CGTN 法语",
    "francais": "CGTN 法语",
    "西班牙语": "CGTN 西班牙语",
    "西语": "CGTN 西班牙语",
    "espanol": "CGTN 西班牙语",
    "俄语": "CGTN 俄语",
    "russian": "CGTN 俄语",
    "阿拉伯语": "CGTN 阿拉伯语",
    "阿语": "CGTN 阿拉伯语",
    "arabic": "CGTN 阿拉伯语",
}


def canonical_cctv(name: str) -> str | None:
    """Return canonical CCTV name, or None if this isn't a CCTV channel."""
    raw = simplified(strip_decorations(name))
    key = match_key(raw).upper()
    if not key.startswith("CCTV"):
        # Names inside known CCTV groups may omit the prefix (e.g. 文化精品).
        return None

    compact = re.sub(r"\s+", "", key)
    m = re.match(r"CCTV(\d{1,2})(PLUS)?(.*)$", compact)
    if not m:
        # CCTV pay channels without a number.
        suffix = re.sub(r"^CCTV-?", "", raw, flags=re.IGNORECASE)
        suffix = re.sub(r"(高清|HD|超清)$", "", suffix, flags=re.IGNORECASE).strip(" -")
        for pay_name, canonical in CCTV_PAY.items():
            if match_key(pay_name) == match_key(suffix):
                return canonical
        if re.search(r"4K", raw, flags=re.IGNORECASE):
            return "CCTV-4K 超高清"
        if re.search(r"8K", raw, flags=re.IGNORECASE):
            return "CCTV-8K 超高清"
        return clean_text(raw)

    number, plus, rest = m.group(1), bool(m.group(2)), m.group(3)
    rest = re.sub(r"^(高清|HD|超清|蓝光)+", "", rest)
    rest = re.sub(r"(高清|HD|超清|蓝光|测试)+$", "", rest)
    # 港澳版/香港版/澳门版 feeds are the same channel with another line.
    rest = re.sub(r"(港澳版?|香港版|澳门版)$", "", rest)

    if number in ("4",) and rest.upper().startswith("K"):
        return "CCTV-4K 超高清"
    if number in ("8",) and rest.upper().startswith("K"):
        return "CCTV-8K 超高清"

    base = CCTV_STANDARD.get(number)
    if plus:
        base = "CCTV-5+ 体育赛事" if number == "5" else f"CCTV-{number}+"
    if base is None:
        base = f"CCTV-{number}"

    if not rest:
        return base

    # CCTV-4 欧洲 / 美洲 / 亚洲 are separate regional feeds.
    if number == "4" and rest in {"欧洲", "美洲", "亚洲"}:
        return f"CCTV-4 {rest}"

    # If the rest is just the standard descriptor, keep the standard name.
    standard_desc = base.split(" ", 1)[1] if " " in base else ""
    if rest == standard_desc:
        return base
    # CCTV-17 sometimes appears as "农村农业" or repeats both spellings.
    if number == "17" and rest in {"农村农业", "农业农村农村农业"}:
        return base
    if rest in {"综合", "财经", "综艺", "中文国际", "体育", "电影", "国防军事", "电视剧",
                "纪录", "科教", "戏曲", "社会与法", "新闻", "少儿", "音乐", "奥林匹克",
                "农业农村", "体育赛事"}:
        return base
    if rest in {"4K", "8K", "超高清"}:
        return f"{base} {rest}"
    return f"{base} {rest}"


def canonical_cetv(name: str) -> str | None:
    raw = simplified(strip_decorations(name))
    compact = re.sub(r"\s+", "", raw).upper()
    if not compact.startswith("CETV") and "中国教育" not in compact:
        return None
    if "中国教育" in compact:
        m = re.search(r"(?:中国教育)?(\d)台", compact)
        if m and m.group(1) in CETV_STANDARD:
            return CETV_STANDARD[m.group(1)]
    m = re.match(r"CETV-?0?(\d)(.*)$", compact)
    if m:
        return CETV_STANDARD.get(m.group(1), f"CETV-{m.group(1)}")
    return clean_text(raw)


def canonical_cgtn(name: str) -> str | None:
    raw = simplified(strip_decorations(name))
    compact = re.sub(r"\s+", "", raw).upper()
    if not compact.startswith("CGTN"):
        return None
    suffix = re.sub(r"^CGTN", "", raw, flags=re.IGNORECASE)
    suffix = re.sub(r"[「」\s\-]+", "", suffix)
    key = match_key(suffix).lower()
    if key in CGTN_STANDARD:
        return CGTN_STANDARD[key]
    for token, canonical in CGTN_STANDARD.items():
        if token and token in key:
            return canonical
    return "CGTN 英语" if not suffix else f"CGTN {clean_text(suffix)}"


SATELLITE_ORDER = [
    "北京卫视",
    "东方卫视",
    "江苏卫视",
    "浙江卫视",
    "湖南卫视",
    "广东卫视",
    "深圳卫视",
    "山东卫视",
    "安徽卫视",
    "河南卫视",
    "湖北卫视",
    "江西卫视",
    "四川卫视",
    "重庆卫视",
    "天津卫视",
    "河北卫视",
    "山西卫视",
    "辽宁卫视",
    "吉林卫视",
    "黑龙江卫视",
    "内蒙古卫视",
    "陕西卫视",
    "甘肃卫视",
    "青海卫视",
    "宁夏卫视",
    "新疆卫视",
    "西藏卫视",
    "云南卫视",
    "贵州卫视",
    "广西卫视",
    "海南卫视",
    "东南卫视",
    "厦门卫视",
    "海峡卫视",
    "三沙卫视",
    "兵团卫视",
    "农林卫视",
    "延边卫视",
    "安多卫视",
    "大湾区卫视",
    "香港卫视",
    "澳门卫视",
]


def canonical_satellite(name: str) -> str:
    value = strip_decorations(name)
    value = re.sub(r"\s*(HD|高清|超清|UHD)$", "", value, flags=re.IGNORECASE)
    value = re.sub(r"(卫视)\s*(4K|8K)$", r"\1 \2", value, flags=re.IGNORECASE)
    mapping = {
        "上海卫视": "东方卫视",
        "福建东南卫视": "东南卫视",
        "中国农林卫视": "农林卫视",
        "兵团卫": "兵团卫视",
    }
    return mapping.get(value, value)


def canonical_cctv_pay(name: str) -> str | None:
    key = match_key(strip_decorations(name))
    for pay_name, canonical in CCTV_PAY.items():
        if match_key(pay_name) == key:
            return canonical
    return None


STAR_ALIASES = OrderedDict(
    [
        ("周星驰", "周星驰电影"),
        ("周星星", "周星驰电影"),
        ("刘德华", "刘德华电影"),
        ("成龙", "成龙电影"),
        ("李连杰", "李连杰电影"),
        ("甄子丹", "甄子丹电影"),
        ("古天乐", "古天乐电影"),
        ("林正英", "林正英电影"),
        ("沈腾", "沈腾电影"),
        ("黄渤", "黄渤电影"),
        ("周润发", "周润发电影"),
        ("王晶", "王晶电影"),
        ("吴京", "吴京电影"),
        ("洪金宝", "洪金宝电影"),
        ("徐克", "徐克电影"),
        ("徐峥", "徐峥电影"),
        ("邓超", "邓超电影"),
        ("梁家辉", "梁家辉电影"),
        ("张卫健", "张卫健电影"),
        ("王宝强", "王宝强电影"),
        ("陈小春", "陈小春电影"),
        ("郭富城", "郭富城电影"),
        ("吴镇宇", "吴镇宇电影"),
        ("强森", "强森电影"),
        ("斯坦森", "斯坦森电影"),
        ("马东锡", "马东锡电影"),
        ("张家辉", "张家辉电影"),
        ("刘青云", "刘青云电影"),
        ("梁朝伟", "梁朝伟电影"),
        ("葛优", "葛优电影"),
        ("范伟", "范伟电影"),
        ("黄秋生", "黄秋生电影"),
        ("任达华", "任达华电影"),
        ("林家栋", "林家栋电影"),
        ("谢霆锋", "谢霆锋电影"),
        ("张曼玉", "张曼玉电影"),
        ("周迅", "周迅电影"),
        ("巩俐", "巩俐电影"),
        ("章子怡", "章子怡电影"),
        ("王祖贤", "王祖贤电影"),
        ("邱淑贞", "邱淑贞电影"),
        ("张敏", "张敏电影"),
        ("朱茵", "朱茵电影"),
        ("吴孟达", "吴孟达电影"),
        ("元彪", "元彪电影"),
        ("樊少皇", "樊少皇电影"),
        ("邹兆龙", "邹兆龙电影"),
        ("计春华", "计春华电影"),
        ("徐少强", "徐少强电影"),
        ("曾志伟", "曾志伟电影"),
        ("谭咏麟", "谭咏麟电影"),
        ("林子祥", "林子祥电影"),
        ("许冠杰", "许冠杰电影"),
        ("许冠文", "许冠文电影"),
        ("麦嘉", "麦嘉电影"),
        ("黄百鸣", "黄百鸣电影"),
        ("陈百祥", "陈百祥电影"),
        ("罗家英", "罗家英电影"),
        ("苑琼丹", "苑琼丹电影"),
        ("吴君如", "吴君如电影"),
        ("刘嘉玲", "刘嘉玲电影"),
        ("张柏芝", "张柏芝电影"),
        ("郑伊健", "郑伊健电影"),
    ]
)


def find_star(name: str) -> str | None:
    key = simplified(name)
    for alias, canonical in STAR_ALIASES.items():
        if alias in key:
            return canonical
    return None


SERIES_TITLES = [
    "庆余年",
    "琅琊榜",
    "甄嬛传",
    "延禧攻略",
    "如懿传",
    "芈月传",
    "知否知否",
    "父母爱情",
    "欢乐颂",
    "陈情令",
    "山河令",
    "琉璃",
    "香蜜沉沉烬如霜",
    "花千骨",
    "楚乔传",
    "三生三世十里桃花",
    "锦绣未央",
    "陆贞传奇",
    "美人心计",
    "步步惊心",
    "宫锁心玉",
    "康熙王朝",
    "康熙微服私访记",
    "雍正王朝",
    "乾隆王朝",
    "汉武大帝",
    "大明王朝1566",
    "大秦帝国",
    "大秦赋",
    "走向共和",
    "亮剑",
    "雪豹",
    "士兵突击",
    "我的团长我的团",
    "闯关东",
    "新三国",
    "三国演义",
    "水浒传",
    "新水浒传",
    "西游记",
    "西游记续集",
    "西游记后传",
    "红楼梦",
    "天龙八部",
    "射雕英雄传",
    "神雕侠侣",
    "倚天屠龙记",
    "鹿鼎记",
    "笑傲江湖",
    "碧血剑",
    "书剑恩仇录",
    "雪山飞狐",
    "连城诀",
    "侠客行",
    "封神榜",
    "寻秦记",
    "大唐双龙传",
    "大时代",
    "创世纪",
    "妙手仁心",
    "刑事侦缉档案",
    "法证先锋",
    "法政先锋",
    "洗冤录",
    "金枝欲孽",
    "鉴证实录",
    "陀枪师姐",
    "楚汉骄雄",
    "活佛济公",
    "无心法师",
    "扫黄先锋",
    "少年包青天",
    "神探狄仁杰",
    "爱情公寓",
    "仙剑奇侠传",
    "新白娘子传奇",
    "铁齿铜牙纪晓岚",
    "鬼吹灯",
    "盗墓笔记",
    "老九门",
    "沙海",
    "重启",
    "赘婿",
    "雪中悍刀行",
    "斗破苍穹",
    "斗罗大陆",
    "武动乾坤",
    "将夜",
    "隐秘的角落",
    "沉默的真相",
    "白夜追凶",
    "无证之罪",
    "余罪",
    "我的前半生",
    "都挺好",
    "小欢喜",
    "小舍得",
    "三十而已",
    "伪装者",
    "狂飙",
    "金庸武侠",
    "古龙武侠",
    "陆小凤",
    "陈翔六点半",
    "野蛮亲家",
    "重温经典",
    "影视剧",
    "電視劇",
    "电视剧",
    "武林外传",
    "宰相刘罗锅",
    "大宅门",
    "乔家大院",
    "走西口",
    "白鹿原",
    "平凡的世界",
    "人世间",
    "山海情",
    "觉醒年代",
    "大江大河",
    "人民的名义",
    "扫黑风暴",
    "破冰行动",
    "重案六组",
    "征服",
    "还珠格格",
    "情深深雨濛濛",
    "金粉世家",
    "包青天",
    "七侠五义",
    "隋唐英雄传",
    "隋唐演义",
    "穆桂英挂帅",
    "岳飞传",
    "大军师司马懿",
    "军师联盟",
    "虎啸龙吟",
    "琅琊榜之风起长林",
    "麻雀",
    "和平饭店",
    "潜伏",
    "黎明之前",
    "悬崖",
    "风筝",
    "暗算",
]

MOVIE_TITLES = [
    "逃学威龙",
    "夏洛特烦恼",
    "大话西游",
    "唐伯虎点秋香",
    "九品芝麻官",
    "国产凌凌漆",
    "喜剧之王",
    "食神",
    "赌神",
    "赌侠",
    "英雄本色",
    "喋血双雄",
    "纵横四海",
    "警察故事",
    "醉拳",
    "黄飞鸿",
    "叶问",
    "战狼",
    "流浪地球",
    "哪吒之魔童降世",
    "姜子牙",
    "大圣归来",
    "熊出没",
    "喜羊羊",
    "让子弹飞",
    "我不是药神",
    "寒战",
    "拆弹专家",
    "人在囧途",
    "倩女幽魂",
    "龙门飞甲",
    "功夫",
    "少林足球",
    "美人鱼",
    "西游降魔篇",
    "西游伏妖篇",
    "捉妖记",
    "泰囧",
    "港囧",
    "心花路放",
    "疯狂的石头",
    "疯狂的赛车",
    "无人区",
    "甲方乙方",
    "不见不散",
    "没完没了",
    "大腕",
    "手机",
    "天下无贼",
    "非诚勿扰",
    "集结号",
    "唐山大地震",
    "一九四二",
    "芳华",
    "长津湖",
    "水门桥",
    "红海行动",
    "湄公河行动",
    "无双",
    "扫毒",
    "反贪风暴",
    "使徒行者",
    "追龙",
    "杀破狼",
    "导火线",
    "龙虎门",
    "精武门",
    "陈真",
    "霍元甲",
    "太极张三丰",
    "武状元苏乞儿",
    "审死官",
    "整蛊专家",
    "鹿鼎记",
    "逃学威龙2",
    "逃学威龙3",
    "新龙门客栈",
    "笑傲江湖之东方不败",
    "倩女幽魂2",
    "倩女幽魂3",
    "黄飞鸿之男儿当自强",
    "方世玉",
    "洪熙官",
    "给爸爸的信",
    "中南海保镖",
    "鼠胆龙威",
    "精武英雄",
    "太极宗师",
    "少年黄飞鸿",
]


def contains_series_title(name: str) -> bool:
    key = simplified(name)
    return any(title_matches(key, title) for title in SERIES_TITLES)


def contains_movie_title(name: str) -> bool:
    key = simplified(name)
    return any(title_matches(key, title) for title in MOVIE_TITLES)


def title_matches(key: str, title: str) -> bool:
    """Avoid matching very short titles inside unrelated names.

    Chinese has no word boundaries, so a two-character title such as "狂飙"
    would otherwise match "街头狂飙".  Short titles only match at the start
    (or as the whole name); longer titles may match anywhere.
    """
    title_key = simplified(title)
    if len(title_key) <= 3:
        return key == title_key or key.startswith(title_key)
    return title_key in key


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


PROVINCES = [
    "北京",
    "上海",
    "天津",
    "重庆",
    "河北",
    "山西",
    "辽宁",
    "吉林",
    "黑龙江",
    "江苏",
    "浙江",
    "安徽",
    "福建",
    "江西",
    "山东",
    "河南",
    "湖北",
    "湖南",
    "广东",
    "广西",
    "海南",
    "四川",
    "贵州",
    "云南",
    "西藏",
    "陕西",
    "甘肃",
    "青海",
    "宁夏",
    "新疆",
    "内蒙古",
    "香港",
    "澳门",
    "台湾",
]

HK_TW_KEYWORDS = [
    "翡翠",
    "明珠台",
    "无线",
    "無綫",
    "tvb",
    "mytv",
    "viutv",
    "hoy",
    "now新闻",
    "now財經",
    "now财经",
    "now直播",
    "now sports",
    "now宽频",
    "now tv",
    "rthk",
    "港台电视",
    "凤凰卫视",
    "鳳凰衛視",
    "凤凰中文",
    "鳳凰中文",
    "凤凰资讯",
    "鳳凰資訊",
    "凤凰香港",
    "鳳凰香港",
    "凤凰电影",
    "鳳凰電影",
    "卫视中文台",
    "衛視中文台",
    "澳视",
    "澳視",
    "澳门",
    "澳門",
    "莲花",
    "蓮花",
    "中天",
    "中视",
    "中視",
    "华视",
    "華視",
    "台视",
    "台視",
    "民视",
    "民視",
    "东森",
    "東森",
    "三立",
    "纬来",
    "緯來",
    "八大",
    "龙华",
    "龍華",
    "靖天",
    "美亚",
    "美亞",
    "采昌",
    "天映",
    "catchplay",
    "公视",
    "公視",
    "大爱",
    "大愛",
    "人间卫视",
    "人間衛視",
    "霹雳",
    "霹靂",
    "年代",
    "非凡",
    "亚洲电视",
    "亞洲電視",
    "香港",
    "台湾",
    "台灣",
    "九龙",
    "九龍",
    "有线",
    "有線",
    "无线新闻",
    "now宽频",
    "now tv",
    "客家",
    "原住民族",
    "原住民",
    "寰宇",
    "旅遊生活",
    "旅游生活",
]

KIDS_KEYWORDS = [
    "少儿",
    "儿童",
    "兒童",
    "卡通",
    "动画",
    "動畫",
    "动漫",
    "動漫",
    "亲子",
    "親子",
    "幼儿",
    "幼兒",
    "宝宝",
    "寶寶",
    "幼幼",
    "青少",
    "萌宠",
    "萌寵",
    "熊出没",
    "熊出沒",
    "喜羊羊",
    "超级飞侠",
    "超級飛俠",
    "小猪佩奇",
    "小豬佩奇",
    "奥特曼",
    "奧特曼",
    "名侦探柯南",
    "名偵探柯南",
    "哆啦a梦",
    "哆啦a夢",
    "猫和老鼠",
    "貓和老鼠",
    "海绵宝宝",
    "海綿寶寶",
    "铠甲勇士",
    "鎧甲勇士",
    "巴啦啦小魔仙",
    "乐高",
    "樂高",
    "迪士尼",
    "disney",
    "nick",
    "cartoon",
    "kids",
    "toon",
    "baby",
    "junior",
    "pbs kids",
    "卡酷",
    "金鹰卡通",
    "金鷹卡通",
    "优漫",
    "優漫",
    "嘉佳",
    "哈哈炫动",
    "哈哈炫動",
    "动漫秀场",
    "動漫秀場",
    "新动漫",
    "新動漫",
    "黑莓动画",
    "黑莓動畫",
]

SPORTS_KEYWORDS = [
    "体育",
    "體育",
    "足球",
    "篮球",
    "籃球",
    "网球",
    "網球",
    "高尔夫",
    "高爾夫",
    "羽毛球",
    "乒乓球",
    "排球",
    "台球",
    "赛车",
    "賽車",
    "搏击",
    "搏擊",
    "格斗",
    "格鬥",
    "拳击",
    "拳擊",
    "赛事",
    "賽事",
    "体育休闲",
    "體育休閒",
    "劲爆体育",
    "勁爆體育",
    "五星体育",
    "五星體育",
    "快乐垂钓",
    "快樂垂釣",
    "四海钓鱼",
    "四海釣魚",
    "四海垂钓",
    "武术世界",
    "武術世界",
    "天元围棋",
    "天元圍棋",
    "世界杯",
    "世界盃",
    "nba",
    "nfl",
    "nhl",
    "mlb",
    "pga",
    "f1",
    "ufc",
    "wwe",
    "dazn",
    "bein",
    "espn",
    "sports",
    "sport",
    "golf",
    "tennis",
    "fight",
    "stadium",
]

MOVIE_KEYWORDS = [
    "电影",
    "電影",
    "影院",
    "影厅",
    "影廳",
    "大片",
    "院线",
    "院線",
    "片系列",
    "电影合集",
    "電影合集",
    "专场",
    "專場",
    "贺岁",
    "賀歲",
    "动作片",
    "動作片",
    "喜剧片",
    "喜劇片",
    "爱情片",
    "愛情片",
    "犯罪片",
    "科幻片",
    "科幻",
    "悬疑",
    "懸疑",
    "惊悚",
    "驚悚",
    "恐怖片",
    "恐怖",
    "战争片",
    "戰爭片",
    "丧尸",
    "喪屍",
    "怪兽",
    "怪獸",
    "枪战",
    "槍戰",
    "武侠片",
    "武俠片",
    "玄幻",
    "盗墓",
    "盜墓",
    "谍战",
    "諜戰",
    "灾难片",
    "災難片",
    "怪兽片",
    "怪獸片",
    "硬汉",
    "硬漢",
    "竞速",
    "競速",
    "冒险",
    "冒險",
    "奇幻",
    "爱情喜剧",
    "愛情喜劇",
    "爆笑",
    "搞笑",
    "功夫片",
    "动作电影",
    "動作電影",
    "超级电影",
    "超級電影",
    "经典电影",
    "經典電影",
    "华语影院",
    "華語影院",
    "星光影院",
    "明星大片",
    "全球大片",
    "chc",
    "1905电影网",
    "1905電影網",
    "电影网",
    "電影網",
    "movie",
    "movies",
    "cinema",
    "film",
    "hbo",
    "cinemax",
    "映画",
    "映畫",
    "洋片",
    "天映",
]

LOCAL_MARKERS = [
    "影视生活",
    "影視生活",
    "影视娱乐",
    "影視娛樂",
    "教科影视",
    "教科影視",
    "新闻综合",
    "新聞綜合",
    "新闻频道",
    "新聞頻道",
    "公共频道",
    "公共頻道",
    "都市",
    "经济生活",
    "經濟生活",
    "经济频道",
    "經濟頻道",
    "生活频道",
    "生活頻道",
    "科教频道",
    "科教頻道",
    "文旅",
    "文化娱乐",
    "文化娛樂",
    "影视文艺",
    "影視文藝",
    "电视台",
    "電視台",
    "广播电视台",
    "廣播電視台",
    "综合频道",
    "綜合頻道",
    "一套",
    "二套",
    "第一套",
    "第二套",
]

CITY_NAMES = [
    "北京",
    "上海",
    "天津",
    "重庆",
    "哈尔滨",
    "长春",
    "沈阳",
    "大连",
    "济南",
    "青岛",
    "烟台",
    "潍坊",
    "淄博",
    "临沂",
    "济宁",
    "泰安",
    "石家庄",
    "唐山",
    "保定",
    "邯郸",
    "廊坊",
    "秦皇岛",
    "太原",
    "大同",
    "临汾",
    "运城",
    "郑州",
    "洛阳",
    "开封",
    "安阳",
    "新乡",
    "焦作",
    "许昌",
    "南阳",
    "信阳",
    "驻马店",
    "西安",
    "宝鸡",
    "咸阳",
    "渭南",
    "延安",
    "兰州",
    "天水",
    "银川",
    "西宁",
    "乌鲁木齐",
    "呼和浩特",
    "包头",
    "鄂尔多斯",
    "南京",
    "苏州",
    "无锡",
    "常州",
    "南通",
    "扬州",
    "徐州",
    "盐城",
    "杭州",
    "宁波",
    "温州",
    "嘉兴",
    "湖州",
    "绍兴",
    "金华",
    "台州",
    "舟山",
    "合肥",
    "芜湖",
    "蚌埠",
    "安庆",
    "福州",
    "厦门",
    "泉州",
    "漳州",
    "南昌",
    "赣州",
    "九江",
    "上饶",
    "武汉",
    "宜昌",
    "襄阳",
    "荆州",
    "黄石",
    "长沙",
    "株洲",
    "湘潭",
    "衡阳",
    "岳阳",
    "广州",
    "深圳",
    "珠海",
    "佛山",
    "东莞",
    "中山",
    "惠州",
    "江门",
    "汕头",
    "南宁",
    "桂林",
    "柳州",
    "海口",
    "三亚",
    "成都",
    "绵阳",
    "德阳",
    "宜宾",
    "贵阳",
    "遵义",
    "昆明",
    "大理",
    "丽江",
    "拉萨",
    "香港",
    "澳门",
    "台北",
    "台中",
    "高雄",
]

DRAMA_GROUP_KEYWORDS = ["电视剧", "電視劇", "经典剧场", "經典劇場", "剧场", "劇場", "热剧", "熱劇", "大剧", "大劇"]
MOVIE_GROUP_KEYWORDS = ["电影", "電影", "点播电影", "點播電影", "影院", "影视频道", "影視頻道"]
KIDS_GROUP_KEYWORDS = ["少儿", "少兒", "儿童", "兒童", "卡通", "动画", "動畫", "动漫", "動漫"]
SPORTS_GROUP_KEYWORDS = ["体育", "體育"]
REGION_GROUP_KEYWORDS = ["港澳台", "港台", "香港频道", "香港頻道", "台湾频道", "台灣頻道", "澳门频道", "澳門頻道", "港·澳·台", "港澳"]


def is_cctv_name(name: str) -> bool:
    key = match_key(name).upper()
    return key.startswith("CCTV")


def is_region_name(name: str) -> bool:
    key = match_key(name)
    return any(match_key(word) in key for word in HK_TW_KEYWORDS)


def is_kids_name(name: str) -> bool:
    key = match_key(name)
    return any(match_key(word) in key for word in KIDS_KEYWORDS)


def is_sports_name(name: str) -> bool:
    key = match_key(name)
    if "片" in key or "电影" in key or "影院" in key:
        return False
    return any(match_key(word) in key for word in SPORTS_KEYWORDS)


def is_movie_name(name: str) -> bool:
    key = match_key(name)
    return any(match_key(word) in key for word in MOVIE_KEYWORDS) or contains_movie_title(name)


SERIES_NAME_KEYWORDS = [
    "电视剧",
    "電視劇",
    "剧场",
    "劇場",
    "大剧",
    "大劇",
    "热剧",
    "熱劇",
    "影视剧",
    "影視劇",
    "连续剧",
    "連續劇",
    "剧集",
    "劇集",
    "情景喜剧",
    "情景喜劇",
]


def is_series_name(name: str) -> bool:
    key = match_key(name)
    return any(match_key(word) in key for word in SERIES_NAME_KEYWORDS)


def is_local_name(name: str) -> bool:
    key = match_key(name)
    if any(match_key(marker) in key for marker in LOCAL_MARKERS):
        return True
    if re.match(r"^[\u4e00-\u9fff]{2,6}\d{1,2}$", key) and any(
        city in key for city in CITY_NAMES
    ):
        return True
    # Province/city + channel suffix.  This is mostly for "其他频道" lists.
    if any(place in key for place in PROVINCES + CITY_NAMES) and re.search(
        r"(新闻|综合|公共|都市|经济|生活|科教|文旅|影视|频道|一套|二套)", key
    ):
        return True
    return False


def canonical_movie_name(name: str) -> str:
    value = strip_decorations(name)
    value = re.sub(r"^电影(?=[\u4e00-\u9fff])", "", value)
    value = re.sub(r"\s*(HD|高清|超清)$", "", value, flags=re.IGNORECASE)
    return value.strip(" -_|")


def canonical_series_name(name: str) -> str:
    value = strip_decorations(name)
    value = re.sub(r"[-—]\s*[\u4e00-\u9fff]{2,4}版$", "", value)
    value = re.sub(r"\s*(HD|高清|超清)$", "", value, flags=re.IGNORECASE)
    return value.strip(" -_|")


def canonical_commentary_name(name: str) -> str:
    value = clean_text(name)
    value = re.sub(r"^[•·\s]+", "", value)
    value = re.sub(r"[（(]\s*线路\s*\d+\s*[)）]", "", value, flags=re.IGNORECASE)
    value = value.replace("「", "").replace("」", "").replace("【", "").replace("】", "")
    value = re.sub(r"[•·]\s*\d+", "", value)
    value = re.sub(r"\s*(HD|高清|超清|蓝光)$", "", value, flags=re.IGNORECASE)
    value = re.sub(r"(说电影|电影说|讲电影|看电影|影视解说|电影解说)\d{1,2}$", r"\1", value)
    value = re.sub(r"(?<![0-9])\d{1,2}$", "", value)
    value = re.sub(r"(?<=[\u4e00-\u9fff])[vVxX]$", "", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip(" -_|")


def canonical_local_name(name: str) -> str:
    value = strip_decorations(name)
    value = re.sub(r"\s*(HD|高清|超清)$", "", value, flags=re.IGNORECASE)
    return value.strip(" -_|")


def classify(name: str, group: str) -> str | None:
    """Return one of CATEGORY_ORDER, or None when the channel should be dropped."""
    raw_name = strip_decorations(name)
    if is_noise_name(raw_name):
        return None
    key_name = match_key(raw_name)
    key_group = match_key(group)
    if not key_name:
        return None
    if is_foreign_channel(raw_name, group):
        return None
    # CETV / CGTN are intentionally excluded from the output.
    if key_name.startswith("CETV") or key_name.startswith("CGTN") or "中国教育" in key_name:
        return None
    if any(word in key_group for word in ["咪视界", "咪視界", "百视通", "至臻视界"]):
        return None
    if "收藏" in key_group:
        return None
    if "游戏" in key_group or any(word in key_name for word in ["游戏", "斗地主", "电竞"]):
        return None
    platform_groups = [
        "虎牙直播",
        "斗鱼直播",
        "哔哩哔哩",
        "b站直播",
        "抖音直播",
        "快手直播",
        "酷狗直播",
        "来疯直播",
        "twitch直播",
        "yy直播",
    ]
    if any(word in key_group for word in platform_groups):
        # Streaming-platform groups are mostly personal live rooms.  Keep
        # only channels that explicitly name a star, a known series or a
        # known movie; everything else is noise.
        if not (
            find_star(raw_name)
            or contains_series_title(raw_name)
            or contains_movie_title(raw_name)
            or is_movie_commentary_name(name)
        ):
            return None
    event_groups = {
        "赛事回放",
        "u17世界杯",
        "中nbl",
        "亚精英赛",
        "印度甲",
        "国际友谊",
        "土杯",
        "沙特甲",
        "波兰杯",
        "咪咕赛事",
    }
    if key_group in event_groups:
        return None

    # 1) National channels.  This is checked first so CCTV-6/CCTV-14 etc. never
    # get pulled into movie or kids groups.
    if is_cctv_name(raw_name):
        return "央视频道"

    # 2) CCTV pay channels are often listed without the "CCTV" prefix.
    if canonical_cctv_pay(raw_name):
        return "央视频道"

    # 3) Movie/TV commentary channels.
    if any(match_key(word) in key_group for word in ["电影解说", "影视解说"]):
        return "电影解说"
    if is_movie_commentary_name(name):
        return "电影解说"

    # 4) Kids / anime.
    if any(match_key(word) in key_group for word in KIDS_GROUP_KEYWORDS) or is_kids_name(raw_name):
        return "少儿动漫"

    # 5) Sports.
    if any(match_key(word) in key_group for word in SPORTS_GROUP_KEYWORDS) or is_sports_name(raw_name):
        return "体育频道"

    # 6) Drama / series.  Check known titles before star names so that
    # "鹿鼎记-周星驰版" stays in 影视剧场.
    if any(match_key(word) in key_group for word in DRAMA_GROUP_KEYWORDS):
        return "影视剧场"
    if is_series_name(raw_name):
        return "影视剧场"
    if contains_series_title(raw_name):
        return "影视剧场"

    # 7) Star movie channels.
    if find_star(raw_name):
        return "明星剧场"

    # Local entertainment channels such as 东阳影视生活 / 哈尔滨影视 are
    # regional channels, not movie channels, even when their upstream group is
    # called 电影频道.
    if (
        is_local_name(raw_name)
        and any(token in key_name for token in ["影视", "影院", "电影"])
        and not is_movie_name(raw_name)
    ):
        return "地方频道"

    # 8) Movie channels.
    if any(match_key(word) in key_group for word in MOVIE_GROUP_KEYWORDS) or is_movie_name(raw_name):
        return "电影轮播"

    # 9) HK / Macau / Taiwan channels that are not clearly sports/kids/movie
    # channels (those were handled above).
    if any(word in key_group for word in REGION_GROUP_KEYWORDS) or is_region_name(raw_name):
        return "港澳台"

    # 10) Satellite channels.  "香港卫视" / "澳门卫视" / "凤凰卫视" are caught
    # by the region check above.
    if "卫视" in key_name:
        return "卫视频道"

    # 11) Local / provincial channels.
    if "地方" in key_group or is_local_name(raw_name):
        return "地方频道"

    # 12) Province/city group names.
    if any(p in key_group for p in PROVINCES) and (
        "频道" in key_group or "综合" in key_group or "影视" in key_group
    ):
        if not any(match_key(word) in key_group for word in ["电影", "影院", "少儿", "体育"]):
            return "地方频道"

    return None


def canonical_name(name: str, category: str) -> str:
    if category == "央视频道":
        pay = canonical_cctv_pay(name)
        if pay:
            return pay
        cctv = canonical_cctv(name)
        if cctv:
            return cctv
        cetv = canonical_cetv(name)
        if cetv:
            return cetv
        cgtn = canonical_cgtn(name)
        if cgtn:
            return cgtn
        return strip_decorations(name)
    if category == "卫视频道":
        return canonical_satellite(name)
    if category == "明星剧场":
        return find_star(name) or strip_decorations(name)
    if category == "电影解说":
        return canonical_commentary_name(name)
    if category == "影视剧场":
        return canonical_series_name(name)
    if category == "电影轮播":
        return canonical_movie_name(name)
    return canonical_local_name(name)


# ---------------------------------------------------------------------------
# Playlist parsing
# ---------------------------------------------------------------------------


@dataclass
class Source:
    index: int
    name: str
    url: str
    ua: str = ""
    timeout: float = 20.0
    epg: str = ""


@dataclass
class Entry:
    name: str
    url: str
    group: str
    source: Source
    logo: str = ""
    order: int = 0


def split_extinf(line: str) -> tuple[str, str]:
    """Split '#EXTINF:...,Channel Name' at the first comma outside quotes."""
    in_quotes = False
    escaped = False
    comma = -1
    for i, ch in enumerate(line):
        if ch == "\\" and not escaped:
            escaped = True
            continue
        if ch == '"' and not escaped:
            in_quotes = not in_quotes
        elif ch == "," and not in_quotes:
            comma = i
            break
        escaped = False
    if comma < 0:
        comma = line.rfind(",")
    if comma < 0:
        return line, ""
    return line[:comma], line[comma + 1 :].strip()


def parse_m3u(text: str, source: Source, start_order: int) -> list[Entry]:
    entries: list[Entry] = []
    pending: dict[str, str] | None = None
    order = start_order
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXTM3U"):
            continue
        if line.startswith("#EXTINF"):
            attrs, name = split_extinf(line)
            name = clean_text(name)
            if re.search(r"(?:tvg-name|group-title|tvg-id)\s*=", name):
                # Some upstream playlists contain nested/broken attribute
                # quotes.  The actual channel name is the final comma segment.
                name = clean_text(name.rsplit(",", 1)[-1]).strip('"\'')
            group_match = re.search(r'group-title="([^"]*)"', attrs)
            logo_match = re.search(r'tvg-logo="([^"]*)"', attrs)
            pending = {
                "name": name,
                "group": clean_text(group_match.group(1)) if group_match else "",
                "logo": clean_text(logo_match.group(1)) if logo_match else "",
            }
            continue
        if line.startswith("#EXTGRP:") and pending is not None:
            pending["group"] = clean_text(line.split(":", 1)[1])
            continue
        if line.startswith("#"):
            continue
        if pending is None:
            continue
        url = line.strip().strip('"\'')
        if url and not url.startswith("#") and re.match(
            r"^(https?|rtmp|rtsp)://", url, re.IGNORECASE
        ):
            entries.append(
                Entry(
                    name=pending["name"],
                    url=url,
                    group=pending["group"],
                    source=source,
                    logo=pending["logo"],
                    order=order,
                )
            )
            order += 1
        pending = None
    return entries


def parse_txt(text: str, source: Source, start_order: int) -> list[Entry]:
    entries: list[Entry] = []
    group = ""
    order = start_order
    for raw_line in text.splitlines():
        line = raw_line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        if "#genre#" in line:
            group = clean_text(line.split("#genre#", 1)[0]).strip(",")
            continue
        if "," not in line:
            continue
        name, url = line.split(",", 1)
        name = clean_text(name)
        url = url.strip().strip('"\'')
        if not name or not re.match(r"^(https?|rtmp|rtsp)://", url, re.IGNORECASE):
            continue
        entries.append(
            Entry(name=name, url=url, group=group, source=source, logo="", order=order)
        )
        order += 1
    return entries


def parse_playlist(text: str, source: Source, start_order: int) -> list[Entry]:
    head = text[:4096].lstrip("\ufeff \t\r\n")
    if "#EXTM3U" in head or "#EXTINF" in head:
        return parse_m3u(text, source, start_order)
    return parse_txt(text, source, start_order)


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------


SSL_CONTEXT = ssl.create_default_context()
SSL_CONTEXT.check_hostname = False
SSL_CONTEXT.verify_mode = ssl.CERT_NONE


def url_variants(url: str) -> list[str]:
    variants = [url]

    def add(candidate: str) -> None:
        if candidate and candidate not in variants:
            variants.append(candidate)

    # gh-proxy / ghproxy / ghfast wrappers -> direct raw.githubusercontent.com
    m = re.search(r"^https?://[^/]+/(https?://.+)$", url)
    if m and any(token in url for token in ("gh-proxy", "ghproxy", "ghfast", "ghmirror")):
        add(m.group(1))
        add("https://ghfast.top/" + m.group(1))
    if "down.nigx.cn/raw.githubusercontent.com/" in url:
        add("https://" + url.split("down.nigx.cn/", 1)[1])
    # jsDelivr -> raw
    m = re.match(r"https://cdn\.jsdelivr\.net/gh/([^/]+)/([^@/]+)@([^/]+)/(.*)", url)
    if m:
        add(f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}/{m.group(4)}")
    # raw -> a couple of public mirrors
    if url.startswith("https://raw.githubusercontent.com/"):
        add("https://ghfast.top/" + url)
        add("https://gh-proxy.org/" + url)
    return variants


def decode_body(body: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "big5", "utf-8"):
        try:
            return body.decode(encoding)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="replace")


def fetch_source(source: Source) -> tuple[Source, str | None, str]:
    last_error = ""
    headers = {
        "User-Agent": source.ua or DEFAULT_UA,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    for url in url_variants(source.url):
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=source.timeout, context=SSL_CONTEXT) as resp:
                    body = resp.read()
                    if not body:
                        raise ValueError("empty response")
                    text = decode_body(body)
                    stripped = text.lstrip()
                    if stripped.startswith("<!DOCTYPE") or stripped.startswith("<html"):
                        raise ValueError("HTML response instead of playlist")
                    if not any(token in text[:8192] for token in ("#EXTM3U", "#EXTINF", "#genre#")):
                        raise ValueError("not a playlist")
                    return source, text, "OK"
            except Exception as exc:  # noqa: BLE001 - one dead source must not stop the build
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt == 0:
                    continue
    return source, None, last_error or "unknown error"


def load_sources(path: Path) -> list[Source]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path} must contain a JSON array")
    sources: list[Source] = []
    for index, item in enumerate(data):
        if not isinstance(item, dict) or not item.get("url"):
            continue
        sources.append(
            Source(
                index=index,
                name=str(item.get("name") or f"source-{index}"),
                url=str(item["url"]),
                ua=str(item.get("ua") or ""),
                timeout=float(item.get("timeout") or 20),
                epg=str(item.get("epg") or ""),
            )
        )
    return sources


def fetch_all(sources: list[Source], workers: int) -> list[tuple[Source, str | None, str]]:
    results: list[tuple[Source, str | None, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(fetch_source, source): source for source in sources}
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())
    results.sort(key=lambda item: item[0].index)
    return results


# ---------------------------------------------------------------------------
# Probing (optional)
# ---------------------------------------------------------------------------


def probe_url(url: str, ua: str, timeout: float) -> bool:
    if not re.match(r"^https?://", url, re.IGNORECASE):
        # rtmp/rtsp cannot be validated with urllib; keep them.
        return True
    headers = {
        "User-Agent": ua or DEFAULT_UA,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as resp:
            content_type = (resp.headers.get("Content-Type") or "").lower()
            body = resp.read(8192)
            if body.startswith(b"#EXTM3U") or b"#EXT-X-" in body:
                return True
            if content_type.startswith(("video/", "audio/", "application/vnd.apple.mpegurl",
                                        "application/x-mpegurl", "application/x-mpeg")):
                return True
            if content_type.startswith("text/plain") and b"#EXTM3U" in body:
                return True
            return False
    except Exception:
        return False


def filter_by_probe(
    grouped: "OrderedDict[str, OrderedDict[str, list[Entry]]]",
    workers: int,
    timeout: float,
) -> "OrderedDict[str, OrderedDict[str, list[Entry]]]":
    tasks: list[tuple[str, str, Entry]] = []
    for category, channels in grouped.items():
        for name, entries in channels.items():
            for entry in entries:
                tasks.append((category, name, entry))
    if not tasks:
        return grouped
    results: dict[tuple[str, str, str], bool] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        future_map = {
            executor.submit(probe_url, entry.url, entry.source.ua, timeout): (category, name, entry.url)
            for category, name, entry in tasks
        }
        for future in concurrent.futures.as_completed(future_map):
            results[future_map[future]] = future.result()
    filtered: "OrderedDict[str, OrderedDict[str, list[Entry]]]" = OrderedDict()
    for category, channels in grouped.items():
        filtered_channels: "OrderedDict[str, list[Entry]]" = OrderedDict()
        for name, entries in channels.items():
            alive = [
                entry
                for entry in entries
                if results.get((category, name, entry.url), False)
            ]
            if alive:
                filtered_channels[name] = alive
        filtered[category] = filtered_channels
    return filtered


# ---------------------------------------------------------------------------
# Grouping / rendering
# ---------------------------------------------------------------------------


def collect_channels(entries: Iterable[Entry], max_lines: int) -> "OrderedDict[str, OrderedDict[str, list[Entry]]]":
    """Group entries by category -> canonical channel name -> unique URLs."""
    grouped: "OrderedDict[str, OrderedDict[str, list[Entry]]]" = OrderedDict(
        (category, OrderedDict()) for category in CATEGORY_ORDER
    )
    seen_urls: set[str] = set()
    platform_sources = {"B站直播", "虎牙一起看", "斗鱼一起看", "YY轮播"}
    for entry in sorted(entries, key=lambda item: (item.source.index, item.order)):
        if entry.source.name in platform_sources and not (
            find_star(entry.name)
            or contains_series_title(entry.name)
            or contains_movie_title(entry.name)
            or is_movie_commentary_name(entry.name)
        ):
            continue
        category = classify(entry.name, entry.group)
        if not category:
            continue
        name = canonical_name(entry.name, category)
        if not name or is_noise_name(name):
            continue
        # Strip an existing provider/line suffix that survived cleanup.
        name = re.sub(r"\s*[（(]\s*线路\s*\d+\s*[)）]$", "", name).strip()
        if not name:
            continue
        url = entry.url.strip()
        if not url or url in seen_urls:
            continue
        bucket = grouped[category].setdefault(name, [])
        if max_lines > 0 and len(bucket) >= max_lines:
            continue
        seen_urls.add(url)
        bucket.append(entry)
    return grouped


CHINESE_DIGITS = "零一二三四五六七八九"


def chinese_number(number: int) -> str:
    if number <= 0:
        return str(number)
    if number < 10:
        return CHINESE_DIGITS[number]
    if number < 20:
        return "十" + (CHINESE_DIGITS[number % 10] if number % 10 else "")
    if number < 100:
        tens, ones = divmod(number, 10)
        return CHINESE_DIGITS[tens] + "十" + (CHINESE_DIGITS[ones] if ones else "")
    return str(number)


def cctv_sort_key(name: str) -> tuple:
    m = re.match(r"CCTV-(\d{1,2})(\+)?", name)
    if m:
        return (0, int(m.group(1)), 1 if m.group(2) else 0, name)
    if name.startswith("CCTV-4K"):
        return (1, 0, 0, name)
    if name.startswith("CCTV-8K"):
        return (1, 1, 0, name)
    if name.startswith("CCTV "):
        return (2, 0, 0, name)
    if name.startswith("CETV"):
        return (3, 0, 0, name)
    if name.startswith("CGTN"):
        return (4, 0, 0, name)
    return (5, 0, 0, name)


def satellite_sort_key(name: str) -> tuple:
    uhd = bool(re.search(r"(?:^|\s)(?:4K|8K)(?:\s|$)", name, flags=re.IGNORECASE))
    quality_rank = 0 if uhd else 1
    for index, base in enumerate(SATELLITE_ORDER):
        if name == base:
            return (quality_rank, index, 0, name)
        if name.startswith(base + " "):
            return (quality_rank, index, 1, name)
    return (quality_rank, len(SATELLITE_ORDER), 0, name)


def order_channels(category: str, names: Iterable[str]) -> list[str]:
    names = list(names)
    if category == "央视频道":
        return sorted(names, key=cctv_sort_key)
    if category == "卫视频道":
        return sorted(names, key=satellite_sort_key)
    return names


def escape_attr(value: str) -> str:
    return value.replace('"', "'").replace("\n", " ")


def render_m3u(
    grouped: "OrderedDict[str, OrderedDict[str, list[Entry]]]",
    epg_url: str,
) -> tuple[str, dict[str, tuple[int, int]]]:
    lines = [f'#EXTM3U x-tvg-url="{escape_attr(epg_url)}"']
    stats: dict[str, tuple[int, int]] = {}
    for category in CATEGORY_ORDER:
        channels = grouped.get(category, OrderedDict())
        line_count = 0
        for name in order_channels(category, channels.keys()):
            entries = channels[name]
            multiple = len(entries) > 1
            for index, entry in enumerate(entries, start=1):
                if not multiple:
                    display_name = name
                elif category == "明星剧场":
                    display_name = f"{name}{chinese_number(index)}"
                else:
                    display_name = f"{name} (线路{index})"
                display_name = display_name.replace(",", " ")
                # Commas inside a quoted attribute are legal M3U, but many
                # players split on the first comma.  Percent-encode them so
                # channel names never get polluted by logo query strings.
                logo = escape_attr(entry.logo).replace(",", "%2C")
                safe_name = escape_attr(name)
                lines.append(
                    f'#EXTINF:-1 tvg-id="{safe_name}" tvg-name="{safe_name}" '
                    f'tvg-logo="{logo}" group-title="{category}",{display_name}'
                )
                lines.append(entry.url)
                line_count += 1
        if line_count:
            stats[category] = (len(channels), line_count)
    return "\n".join(lines) + "\n", stats


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def build(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    upstream_path = (root / args.input).resolve()
    output_path = (root / args.output).resolve()

    sources = load_sources(upstream_path)
    if not sources:
        print(f"[error] no sources in {upstream_path}", file=sys.stderr)
        return 2
    print(f"[fetch] {len(sources)} upstream sources")

    fetch_results = fetch_all(sources, args.source_workers)
    entries: list[Entry] = []
    ok_count = 0
    for source, text, status in fetch_results:
        if text is None:
            print(f"[skip] {source.name}: {status}")
            continue
        parsed = parse_playlist(text, source, len(entries))
        if not parsed:
            print(f"[skip] {source.name}: parsed 0 channels")
            continue
        ok_count += 1
        entries.extend(parsed)
        print(f"[ok]   {source.name}: {len(parsed)} channels")

    if not entries:
        print("[error] no channels parsed from any upstream", file=sys.stderr)
        return 3

    grouped = collect_channels(entries, args.max_lines)
    if args.probe:
        print(f"[probe] checking {sum(len(v) for c in grouped.values() for v in c.values())} streams")
        grouped = filter_by_probe(grouped, args.probe_workers, args.probe_timeout)

    output_text, stats = render_m3u(grouped, args.epg)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(output_text, encoding="utf-8")

    if args.dump_unmatched:
        unmatched_path = Path(args.dump_unmatched)
        unmatched_path.parent.mkdir(parents=True, exist_ok=True)
        with unmatched_path.open("w", encoding="utf-8") as handle:
            for entry in entries:
                if classify(entry.name, entry.group) is None:
                    handle.write(f"{entry.source.name}\t{entry.group}\t{entry.name}\t{entry.url}\n")
        print(f"[debug] unmatched names written to {unmatched_path}")

    total_channels = sum(channel_count for channel_count, _ in stats.values())
    total_lines = sum(line_count for _, line_count in stats.values())
    print(f"[build] sources ok={ok_count}/{len(sources)} parsed={len(entries)} kept={total_channels} channels / {total_lines} lines")
    for category in CATEGORY_ORDER:
        if category in stats:
            channel_count, line_count = stats[category]
            print(f"[group] {category}: {channel_count} channels / {line_count} lines")
        else:
            print(f"[group] {category}: 0 channels / 0 lines")
    print(f"[write] {output_path}")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="repository root (default: current directory)")
    parser.add_argument("--input", default="live/upstream.json", help="upstream JSON path")
    parser.add_argument("--output", default="live/live.m3u", help="output M3U path")
    parser.add_argument("--max-lines", type=int, default=0, help="maximum streams kept per channel (0 = unlimited)")
    parser.add_argument("--source-workers", type=int, default=8, help="parallel source downloads")
    parser.add_argument("--probe", action="store_true", help="probe every stream and drop dead URLs")
    parser.add_argument("--probe-workers", type=int, default=64, help="parallel stream probes")
    parser.add_argument("--probe-timeout", type=float, default=6.0, help="stream probe timeout in seconds")
    parser.add_argument("--epg", default=DEFAULT_EPG, help="x-tvg-url value")
    parser.add_argument("--dump-unmatched", metavar="FILE", help="write unmatched names for tuning")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return build(args)


if __name__ == "__main__":
    raise SystemExit(main())
