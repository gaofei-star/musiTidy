---
name: musitidy
description: 本地音乐库管家（Local music library manager）——标签编辑、流派分类、重复检测与安全去重。当用户要求「整理/分类/去重/编辑标签/完善流派」本地音乐库（Roon/Plex/Jellyfin 等数据库驱动播放器管理的曲库）时使用。核心安全红线：只写标签不移动文件、永不删除、DRY-RUN 先行、全程审计可回滚。
---

# musiTidy — 本地音乐库管家 Skill

面向**数据库驱动播放器（Roon / Plex / Jellyfin）管理的本地音乐库**做：
1. **扫描与统计**：一次扫描生成 `tracks.ndjson`（单一事实来源），统计覆盖率/格式/码率分布。
2. **流派完善**：226 种原始写法 → 标准词表（默认 Roon 31 流派）+ 缺失流派多策略推断（置信度分级）。
3. **重复检测与去重**：精确哈希 → 元数据模糊 → 属性比对三级流水线；每组保留质量分最高者，其余进隔离区（**不删除**）。
4. **安全回滚**：标签写入走审计日志（`rollback` 逐首还原）；隔离移动走 manifest（`quarantine-undo` 一键还原）。

## 何时使用
- 用户说「给音乐库完善 genre/流派标签」「清理重复文件」「按流派/风格/作曲家分类」「整理音乐库」等。
- 库所在位置可能是本地目录、NAS SMB 挂载（如 `/Volumes/music`）、网络盘。
- **不适用**：仅询问音乐知识、或库中无音频文件。

## ⚠️ 安全红线（必须遵守，不可商量）
1. **永不删除文件**。重复/低质文件的处理 = 移动到 `<库根>/quarantine/` 隔离区 + manifest 记录，`quarantine-undo` 可还原。任何「删除」「清理」意图都先转成隔离提案。
2. **DRY-RUN 先行**：所有写操作默认只出提案（JSON/HTML）。用户明确确认后才加 `--apply` 执行。每一步都先给用户看「将做什么、多少首、影响多大」。
3. **只写元数据，不移动目录结构**。物理移动/重命名会破坏 Roon 的播放列表/收藏/播放次数（Roon 按路径+指纹识别曲目）。组织需求（按流派/风格/作曲家归类）通过「写标签 + 出虚拟分组提案」满足，绝不擅自改目录。
4. **格式保护**：DFF / WV / WAV 无法由 mutagen 稳定写入 → **跳过**，绝不冒险。
5. **执行前试写**：全量写入前先 `--limit 50` 试写并在磁盘上读回验证（50/50 一致再放行全量）。
6. **幂等可续跑**：写入带「无变化即跳过」守卫；中断后重跑 `--apply` 会续写，不重复不覆盖。

## 工作流（CLI 全流程）
```bash
cd <工作目录>
# 0) 依赖
pip install mutagen            # 或 pip install -e .

# 1) 扫描（只读，生成快照）
musitidy scan /Volumes/music --out tracks.ndjson

# 2) 统计 + 报告（只读）
musitidy analyze --tracks tracks.ndjson --html report.html

# 3) 流派提案（只读，不写盘）
musitidy genre --tracks tracks.ndjson --propose genre_proposal.json
#    给用户看：覆盖率 before→after、改写/清除/补全数量、Top 流派分布、未决项

# 4) 用户确认后执行（先试写再全量）
musitidy genre --tracks tracks.ndjson --apply --conf high+medium --limit 50   # 试写
musitidy genre --tracks tracks.ndjson --apply                                # 全量
#    写盘后必须读回抽查验证（读 3-10 首确认与日志 new 一致）

# 5) 重复提案（只读）
musitidy dedup --tracks tracks.ndjson --propose dedup_proposal.json --html dedup.html
#    给用户看：重复组数、可隔离曲目数、可回收空间、每组保留谁及原因

# 6) 用户确认后隔离（移动，非删除）
musitidy isolate /Volumes/music --proposal dedup_proposal.json --apply

# 7) 回滚（如需要）
musitidy rollback musitidy_changes.log.jsonl --apply          # 回滚标签
musitidy quarantine-undo /Volumes/music --apply               # 还原隔离
```

## 关键实现要点（Agent 接手时的速查）
- **单一事实来源**：一切分析基于 `tracks.ndjson`（`scanner.load_tracks`），不要反复重扫/重开文件。
- **流派引擎** `musitidy/genres.py`：`GenreEngine.canon()` 规范化 + `infer()` 五层策略（b1 同目录→b2 艺人词典→b3 同艺人→b4 关键词→b5 路径）。
  - **顺序铁律**：JAZZ_STRONG 必须先于 CLASSICAL，否则爵士四重奏被误判古典。
  - **合辑占位**：`VA_ALIASES`（various artists/va/群星/合辑…）必须从艺人传播中剔除。
  - 置信度：high（艺人词典/强关键词/同艺人≥70%）与 medium（同目录/路径/姓氏）分开，`--conf high` 可只取高置信。
- **标签写入** `musitidy/tags.py`：所有写走 `write_genre()`，格式感知（Vorbis 真列表 / ID3 用 `/` 连接 / MP4 列表 / APEv2 null 分隔）；清空=删 key；`SKIP_EXT={dff,wv,wav}`。
- **审计** `musitidy/audit.py`：每次写盘记 `{path,fmt,old,new,act,why}`；`rollback` 先比对当前值==new 才还原 old（不覆盖后续编辑）。
- **去重** `musitidy/dedup.py`：`audio_hash` 跳标签区哈希 → 元数据 LCS 相似度 ≥0.92 + 时长差 ≤2.5s → `quality_score`（格式分+码率/采样+标签完整度）选 keeper。
- **隔离** `musitidy/quarantine.py`：移动进 `quarantine/` 保相对路径，manifest 追加记录；后续扫描自动排除隔离区。

## 执行后收尾
- 告诉用户：**在 Roon 对该音乐存储做 Rescan / Force Rescan**（或等文件 watcher 自动重读）流派才生效。
- 汇报最终统计 + 任何警告项 + 生成的审计/提案文件路径。
- 未决项（如 Various Artists 合辑无法自动判流派）保持不动，说明原因并给出后续方案（Roon 元数据反写/手动）。
