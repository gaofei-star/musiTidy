# musiTidy 🎵

**Local music library manager: tag editing, classification, duplicate detection & safe dedup.**
本地音乐库管家：标签编辑 · 分类整理 · 重复查找与安全去重。

> **Roon-compatible by design** — 学自 Roon 的工作模式：不动文件、纯元数据操作、先出提案再执行、全程可回滚。

---

## 为什么做这个项目（背景）

我们为一套 10.5 万首、由 Roon 管理的 NAS 音乐库做查重与分类时，沉淀出一整套经过真实检验的方法论，并把它提炼成这个可复用的开源工具：

- **Roon 是数据库驱动的**：它靠「路径 + 指纹」识别曲目，播放列表/收藏/播放次数都挂在它自己的数据库上 —— **物理移动文件会弄坏一切**。所以 musiTidy 的默认动作是「只写标签」，任何移动/隔离都要你显式批准，且全部可回滚。
- **Roon 的流派是一套策展词表，不是自由文本**：我们把 226 种原始写法（Classique/Klassik/古典/Game/港乐…）规范到一套可配置的标准词表（默认 31 个 Roon 流派），并推断缺失流派。
- **安全第一**：**永远不删除文件**。重复文件进隔离区（quarantine/，可一键还原）；标签写入走审计日志（可逐首回滚）；所有操作默认 **DRY-RUN**，先出 JSON 提案给你审。

## 实测效果（真实 105,202 首库）

| 指标 | 数值 |
|---|---|
| 流派覆盖率 | 31.6% → **82.5%** |
| 规范化改写 | 14,764 首（226 种写法 → 标准词表） |
| 垃圾值清除 | 593 首（乱码/Other/Unknown/占位） |
| 缺失流派补全 | 54,506 首（多策略推断 + 置信度分级） |
| 词表外值 / 空补全 / 误判 | **0 / 0 / 0**（校验全过） |

## 安装

```bash
pip install .            # 或：pip install mutagen
```

## 快速开始（全程 DRY-RUN 优先）

```bash
# 1) 扫描库 → tracks.ndjson（单一事实来源）
musitidy scan /Volumes/music --out tracks.ndjson

# 2) 统计（覆盖率、格式分布、顶层目录）
musitidy analyze --tracks tracks.ndjson --html report.html

# 3) 流派：规范化 + 补全 → 先出提案（不写盘）
musitidy genre --tracks tracks.ndjson --propose genre_proposal.json

# 4) 审阅后执行（可选 --conf high 仅高置信；--limit 50 先试写）
musitidy genre --tracks tracks.ndjson --apply --conf high+medium --limit 50
musitidy genre --tracks tracks.ndjson --apply

# 5) 找重复 → 出提案（保留每组质量分最高者）
musitidy dedup --tracks tracks.ndjson --propose dedup_proposal.json --html dedup.html

# 6) 审阅后把非保留项移入 quarantine/（不是删除！）
musitidy isolate /Volumes/music --proposal dedup_proposal.json --apply

# 7) 后悔药：全部可逆
musitidy rollback musitidy_changes.log.jsonl --apply     # 回滚标签
musitidy quarantine-undo /Volumes/music --apply          # 还原隔离文件
```

## 核心设计

```
scan ──► tracks.ndjson ──► ┌─ genre  : 规范化 + 多策略推断（置信度）
                           ├─ dedup  : 精确哈希 → 元数据模糊 → 属性比对
                           └─ analyze: 统计 / 报告
                                 │
                          proposal JSON（DRY-RUN）
                                 │
                   ┌─────────────┴──────────────┐
                   ▼                            ▼
              --apply 写标签               --apply 移入隔离区
              （audit log 可回滚）         （manifest 可 undo）
```

### 流派推断策略栈（按信号可靠性排序）
1. **同目录传播**（同目录多数派 ≥60%）
2. **艺人权威词典**（作曲家/演奏家/乐团 → 流派，最可靠）
3. **同艺人传播**（≥3 首且多数派 ≥70% 高置信 / ≥50% 中置信）
4. **关键词规则**（顺序有讲究：游戏 > 爵士-强 > 原声 > 民乐 > 古典 > 作曲家姓氏 > 爵士）
5. **路径提示**（目录名：Classical/Jazz/OST/游戏…）

> 踩过的坑（已修复并固化为规则）：爵士四重奏被 `quartet` 关键词误判为古典 → 爵士强信号必须**先于**古典规则；`群星` 是 Various Artists 占位，曾被误赋 Mandopop → 所有合辑占位从艺人传播中剔除。

### 格式感知写入（mutagen 实测验证）
| 格式 | 行为 | 多流派表示 |
|---|---|---|
| FLAC / OGG / OPUS | 可写 | 真列表 |
| MP3 / DSF / AIFF | 可写（ID3） | `/` 连接（Roon 自动拆回多个流派） |
| M4A / ALAC | 可写（MP4） | 列表 |
| APE / WV | 可写（APEv2） | 原生 null 分隔 |
| **DFF / WV / WAV** | **跳过**（mutagen 无法稳定加载，绝不冒险损坏文件） | — |

### 重复检测三级流水线
1. **精确音频哈希**（跳过标签区）→ 一定重复（同录音不同标签）
2. **元数据模糊分组**（标题相似度 ≥0.92 + 时长差 ≤2.5s）
3. **属性比对**（艺人+标题一致、时长吻合，容错专辑标签不可靠的场景）

保留策略：**格式分（无损 > 高码率有损 > 低码率有损）+ 码率/采样率 + 标签完整度**，每组只保留质量分最高者。

## 与 Roon 协同
- 写入纯标签后，Roon 会 watch 到文件变化自动重读；个别不生效就手动 **Settings → Storage → Rescan**。
- 可选 `roonapi` 桥接（`pip install roonapi`）：配对后可以拉取 Roon 自己识别的流派元数据，反写文件标签 —— 用于补全本地推断解决不了的合辑（Various Artists / 空 artist）。
- **绝不**替你做物理重组 —— 那会破坏 Roon 的播放列表与收藏。Roon 自己的 Focus/Bookmark 才是虚拟组织工具。

## 配置
`config/default.toml`：流派词表、推断阈值、隔离目录名、扫描跳过目录。全部可用 `--config` 覆盖。

## 测试

```bash
pip install -e ".[dev]"
pytest
```
冒烟测试用 mutagen 合成微型音频文件跑全链路（scan → genre → dedup → quarantine → rollback），不依赖真实音乐库。

## 路线图
- [x] 扫描 / 统计 / 报告（HTML）
- [x] 流派规范化 + 多策略推断（置信度分级）
- [x] 格式感知标签写入 + 审计回滚
- [x] 重复检测 + 质量分级 + 隔离（非删除）
- [ ] 艺人权威词典扩充（社区共建）
- [ ] Roon API 元数据反写（roon_bridge 完善）
- [ ] 音频内容指纹（chromaprint）做内容级去重
- [ ] GUI（Tauri / 网页）审阅提案

## License
MIT
