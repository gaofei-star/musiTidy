# Contributing · 参与贡献指南

感谢你对 musiTidy 感兴趣！这是一个从真实 10 万+ 首音乐库的整理实战中提炼出来的工具，最需要的是**数据类贡献**——尤其是艺人权威词典。

---

## 🎯 最需要的贡献：艺人权威词典（Artist → Genre）

`musitidy/genres.py` 里的 `ARTIST_GENRE` 是流派推断的**最高置信信号**（b2 层）。每多收录一位知名艺人/作曲家/演奏家/乐团，就有数百首缺流派的曲目被准确补上。

### 怎么加

找到对应分类的 `_reg(...)` 调用，追加名字（**全小写、去括号后缀**）：

```python
ARTIST_GENRE.update(_reg("Jazz", [
    ...
    "chet baker",        # 现有条目
    "dexter gordon",     # ← 新增
]))
```

### 规范（很重要）
| 规则 | 示例 |
|---|---|
| 名字全小写 | `"johann sebastian bach"` 而非 `"J.S. Bach"` |
| 去掉括号/后缀 | `"beyoncé"`（不带 `(feat. ...)`） |
| 中文名 + 拼音都可加 | `"坂本龍一"`、`"ryuichi sakamoto"` |
| 乐团/演奏家属于哪类要想清楚 | `Dave Brubeck Quartet` → **Jazz**（不是 Classical！） |
| 拿不准的分类 | 开 Issue 讨论，或先按最广为人知的标签归 |

### 反例（踩过的坑）
- ❌ 不要加 `"群星"` / `"various artists"` 这类**合辑占位**——它们是 VA 别名，见 `VA_ALIASES`，加了会导致合辑误判。
- ❌ 不要把爵士四重奏归到 Classical（`quartet` 关键词陷阱，我们为此专门加了 `RULE_JAZZ_STRONG`）。

---

## 🐛 报告 Bug

开 Issue 时请包含：
1. 一条示例曲目的**路径结构**（可脱敏）和当前标签；
2. 你期望的流派 vs 实际推断结果；
3. `musitidy analyze --tracks tracks.ndjson` 的输出（如有）。

## 💡 功能建议

Roadmap 见 README。当前最缺：**chromaprint 内容指纹去重**、**Roon API 元数据反写**、**GUI 审阅界面**。有想法先开 Issue 讨论再动手，避免大 PR 被拒。

---

## 🛠 本地开发

```bash
git clone https://github.com/gaofei-star/musiTidy.git
cd musiTidy
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest                      # 全绿再提交
musitidy --help
```

### 提交前检查
- [ ] `pytest` 全绿（CI 也会跑 4 个 Python 版本）
- [ ] 新增了艺人/流派映射 → 在 tests 里补一条断言（参考 `tests/test_core.py::test_genre_engine_normalize_and_infer`）
- [ ] 不改「安全红线」：不新增删除文件的能力；写操作保持 DRY-RUN 默认

## 🔀 PR 流程
1. fork 仓库 → 新建分支（`feat/xxx` 或 `fix/xxx`）
2. 提交 → push → 开 PR，描述里写清楚动机和验证结果
3. 我（维护者）会 review，CI 绿了再合并
