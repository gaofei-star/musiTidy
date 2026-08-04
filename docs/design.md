# musiTidy 设计说明（Design）

本文解释每个关键决策的**为什么**——大部分来自在一套真实 105,202 首、42TB、Roon 管理的 NAS 音乐库上实战验证时踩过的坑。

## 1. 为什么「不动文件」是硬约束

Roon（以及 Plex/Jellyfin 的同级播放器）是**数据库驱动**的：
- 曲目识别 = 路径 + 内容指纹；
- 播放列表 / 收藏 / 播放次数 / 焦点筛选都挂在它自己的数据库上；
- 数据库里的 `path` 一旦失效，曲目就从收藏里消失，播放次数归零。

所以 musiTidy 把「目录重组」从默认能力中拿掉了。分类/归类的诉求通过：
1. **写标签**（genre / composer / albumartist…）让播放器自己重新分组；
2. **出提案**（隔离清单 / 虚拟分组 JSON）由用户显式批准后，才执行「移动进隔离区」这类物理操作，且全程 manifest 记录可还原。

## 2. 流派：策展词表 + 多策略推断

**Roon 的流派是策展词表**。原始标签是自由文本（实测 226 种写法），所以：

### 2.1 规范化
- 多语言映射：`Classique/Klassik/クラシック/古典` → `Classical`；
- 多值拆分：`Rock;Pop`、`R&B / Soul` 按 `;/|,，、` 拆分；
- 垃圾值清除：`Other/Unknown/0/杂项/乱码(PUA区)` → 清空（不写入任何值）；
- mojibake 检测：私有使用区 + 异常 CJK 组合 → 清除。

### 2.2 推断（按信号可靠性排序）
| 层 | 策略 | 置信度 | 依据 |
|---|---|---|---|
| b1 | 同目录多数派（≥60%） | medium | 同一文件夹通常同一流派 |
| b2 | 艺人权威词典 | high | 作曲家/演奏家/乐团 → 流派是**最可靠**的信号 |
| b3 | 同艺人传播（≥3 首，多数派 ≥70% high / ≥50% med） | high/med | 艺人一致性 |
| b4 | 关键词规则（顺序见下） | high/med | 标题/专辑/路径中的强词 |
| b5 | 路径目录名提示 | medium | `Classical/Jazz/OST/游戏/原声…` |

**b4 顺序为什么是铁律**：`RULE_CLASSICAL` 含通用词 `quartet|trio|ensemble|piano…`，若不先把爵士强信号（`jazz|bebop|brubeck|coltrane…`）置前，`Dave Brubeck Quartet`、`Modern Jazz Quartet` 会被误标 Classical。真实事故：62 首被误判，修复 = 增加 `RULE_JAZZ_STRONG` 并调整顺序。

**合辑占位（VA）为什么必须剔除**：`群星` 字面上同时是「Various Artists 中文占位」。若不剔除，粤剧合辑 `群星|夢的衣裳` 会被艺人词典误标 Mandopop。修复 = `VA_ALIASES = {various artists, va, 群星, 合辑, 合輯, …}` 从 b2/b3 的艺人传播路径中排除。

## 3. 格式感知写入（mutagen 实测）

| 容器 | 多流派表示 | 备注 |
|---|---|---|
| Vorbis（FLAC/OGG/OPUS） | 真列表 `GENRE=[A,B]` | 最干净 |
| ID3（MP3/DSF/AIFF） | TCON 单值 `"A/B"` | 播放器/ Roon 自动拆回多流派 |
| MP4（M4A/ALAC） | `©gen=[A,B]` | |
| APEv2（APE/WV） | `Genre` null 分隔 | |
| **DFF/WV/WAV** | **不写** | mutagen 无法稳定加载（WV 抛 IndexError、WAV 不持久），冒险写可能损坏 → `SKIP_EXT` 硬保护 |

清空 = `del key`，绝不写空串（空串会迷惑播放器）。

## 4. 去重三级流水线

1. **精确音频哈希**：哈希**跳过标签区**的载荷（FLAC/Ogg 从头、ID3v2 跳 10 字节头）→ 同录音不同标签的重复文件坍缩为同一哈希。
2. **元数据模糊分组**：标题 LCS 相似度 ≥0.92 + 时长差 ≤2.5s。
3. **属性比对**：艺人+标题一致、时长吻合（容错专辑标签不可靠的散装库）。

**保留策略** = `quality_score`：格式分（DSD/FLAC/APE/WV/ALAC 无损 >> MP3/OGG/OPUS 有损）+ 有损码率档位（320>256>192>128…）+ 无损采样率 + 标签完整度。每组只留最高分；平局按路径字典序确定性选择（可复现）。

## 5. 安全模型

- **永不删除**：去重动作 = 移动进 `quarantine/`（保留相对路径）+ manifest 追加记录；`quarantine-undo` 还原。
- **DRY-RUN 先行**：每个写命令默认只出提案；`--apply` 才执行；`--limit N` 试写；`--conf high` 保守档。
- **审计日志**：每次标签写入记 `{path,fmt,old,new,act,why}`；`rollback` 反向重放，且**先比对当前值==new 才还原**——不覆盖后续编辑，幂等安全。
- **幂等续跑**：写入前先读当前值，「无变化即跳过」→ 中断后重跑即续写。
- **试写验证**：全量前 `--limit 50` 试写 + 磁盘读回比对（本次实战 50/50 通过）。

## 6. 与 Roon 的桥接（可选）

- 写盘后 Roon 靠文件夹 watch 自动重读；兜底手动 Rescan。
- `roonapi` 配对后（需在 Roon → Settings → Extensions 点授权）可拉取 Roon 已识别的流派/艺人元数据，反写文件标签——用于本地推断解决不了的合辑（Various Artists / 空 artist 约 17% 的库）。
- 我们刻意**不**用 Roon API 做物理移动/重命名（破坏数据库），虚拟组织交给 Roon 自己的 Focus/Bookmark。
