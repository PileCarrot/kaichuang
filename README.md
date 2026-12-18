# 开窗

一个不制造信息茧房的个人信息流：每天 10 条新闻、论文、播客单集、长读和书摘，外加一篇能听的早报。

**打开：** https://pilecarrot.github.io/kaichuang/ （手机上可以「添加到主屏幕」）

## 怎么运作

- **阅读页**（`index.html`）：一个静态网页，没有后端。偏好、收藏、笔记、订阅列表都只存在你自己的手机里。
- **内容**（`data/`）：开窗官方的内容每天早上 8 点由 Claude 定时任务生成。它先用 `tools/fetch_candidates.py` 从 `sources.json` 里的约 50 个信源拉取候选，再挑选、读原文、写中文卡片和早报，用豆包语音配音后推送到这里。
- **订阅别的内容源**：在「我的 → 内容来源」里可以添加任何符合 [FEED.md](FEED.md) 格式的网址。

## 让 AI 每天给你自己生成一份

用模板仓库 [kaichuang-template](https://github.com/PileCarrot/kaichuang-template)：复制、填一个模型 API key、打开 Pages，三分钟配好，GitHub Actions 免费运行。

## 参与

欢迎提 issue 和 PR，尤其是：

- 好的信源（改 `sources.json`）；
- 阅读页的改进；
- 其他生成方式。
