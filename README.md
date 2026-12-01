# tv-sources

从 `live/upstream.json` 聚合直播源，生成 `live/live.m3u`。

## 分组

输出固定按以下顺序分组，不匹配的频道会被丢弃：

1. 央视频道
2. 卫视频道
3. 地方频道
4. 港澳台
5. 少儿动漫
6. 体育频道
7. 影视剧场
8. 电影轮播
9. 电影解说
10. 明星剧场

`央视频道` 仅保留 CCTV 系列，CETV、CGTN 不输出。
`卫视频道` 中 4K/8K 频道排在最前面。
所有分组都会过滤国外频道；`港澳台` 仅保留港澳台本地频道。

同一频道有多条线路时会保留多条，并按线路编号：

- 普通频道：`CCTV-1 综合 (线路1)`、`CCTV-1 综合 (线路2)`
- 明星剧场：`周星驰电影一`、`周星驰电影二`

## 本地运行

```bash
python3 scripts/build_live.py
```

可选参数：

```bash
# 探测每个直播流是否可访问（耗时较长）
python3 scripts/build_live.py --probe

# 每个频道最多保留 10 条线路（默认不限制）
python3 scripts/build_live.py --max-lines 10

# 输出到其他文件
python3 scripts/build_live.py --output /tmp/live.m3u
```

## GitHub Actions

`.github/workflows/update-live.yml` 会每 6 小时运行一次，也可手动触发。生成结果变化时会自动提交 `live/live.m3u`。

定时任务默认不探测，直接合并上游列表；手动触发时可以勾选 `probe` 逐个探测直播流，只保留可访问的线路。GitHub 海外 Runner 访问国内源可能超时，探测可能误判，建议本地运行 `--probe` 后再提交。

修改分组或名称匹配规则时编辑 `scripts/build_live.py` 中的 `classify()`、`canonical_name()` 和相关关键词表，然后运行 `python3 -m unittest discover -s tests -v`。
