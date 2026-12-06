# 数据回放本机验收 · Q95–Q99

2026-12-06。独立分支 `codex/unified-data-replay` 从已核导航分支 `ab1b31b` 建立，使用 12 月 5 日公开包作为输入。当前交付为本机候选，发布须待负责人查看确认。

- 预览入口为 `http://127.0.0.1:18465/#forecast`。原 `#history` 定位七天对照，`#data` 展开来源。三个入口均支持原有日期、经纬度与半径参数。
- Edge 在 1440×900、1366×768、390×844 实查了首页某日进入回放、点击锋面读数切日、海图及其返回、旧书签、换圈、覆盖未知和真实零。08-22 固定圈（124°E、30°N、20 km）为 300.05 船·小时和 0.933 °C/100 km。两种 10 km 实例坐标见[浏览器回执](unified-replay-preview.json)。
- 既有数据检查通过 922 项，工作台交互 129 项，布局回归通过四档宽度。
- 输入包 SHA-256 为 `7adbac54f2ae4326fefb6ddbd303a489036656762f80754553b2181c92cca7dc`，候选包 SHA-256 为 `b4946d6274723ca99fee2083ccdfe85da4258913c0f53b454314633ba608f828`。运行版本见回执。
- 构建命令为 `python tools/build_unified_replay.py <原导航包.zip> <新候选包.zip>`。解压至独立目录，按包内 README 将 PYTHONPATH 指向该目录的 backend，再从该目录运行 `python -m uvicorn server:app --host 127.0.0.1 --port 18465`。验证命令为 `node tools/check-unified-replay.mjs http://127.0.0.1:18465 <回执.json>`。
