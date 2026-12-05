# 历史预测问答 · 本机审阅

下文留存未配置模型时的查询基线。真实 DeepSeek 问答使用单独的本机隐藏入口。[当前入口、验收与后续步骤](deepseek-local-acceptance.md)

2026-12-05。开发分支 `codex/ai-history-preview`。从本机专用地址 `http://127.0.0.1:18464/?preview=ai#ai` 进入。普通首页和侧栏隐藏此页，直接访问普通 `/#ai` 会回到首页。服务默认不注册 AI 查询路由，启动预览需显式设置 `OCEAN_AI_LOCAL_PREVIEW=1`。

| 本机核验 | 可复查的结果 |
|---|---|
| 9 月 2 日两个 50 km 圈 | 对照圈格 3331，预计 677.80、实测 1032.02 船·小时。追问同日主圈返回格 6168，预计 329.06、实测 305.53 船·小时 |
| 9 月逐日比较 | 60 次圈查询复算。首选格实测高于预计，对照圈为 13/30 个可比日，主圈为 6/20，两圈共同可比 20 天 |
| 海温与来源 | 09-02 东经 123.125°、北纬 27.875° 返回区域海温 30.5 °C。西经 150°、南纬 20° 返回全球格内平均海温 25.0 °C。逐日将这两个位置的接口返回与随包图层独立对值，覆盖 366 天、732 次查询 |
| 状态与操作 | 真实零、覆盖未知、带标记的估算、海温缺测、同格七天、跨月追问、停止重试、刷新恢复和清空会话均有测试。询问明日推荐会提示历史查询范围 |
| 真实模型 | 本机在线问答验收返回 `unconfigured`。已通过的模拟服务测试覆盖请求协议、额度和断连。真实模型问答验收需记录回答本身、数据出处和模型名 |

预览数据母包发行号 `960e31df5cd18fdcab6fc6a9f7140833c3f396a52710742da6614f46f17209f5`。本机候选发行号 `2101434a728659bcde777d5a432e83f4cc12a52c7240f9af75ef8330b14fbef2`，ZIP SHA-256 为 `f3223dc376f7a26beb86c7b0c4b4ea10f23d12a977565252596ffdee7d1fa345`。本机产物目录为 `outputs/ai-history-preview-1205`。保留 `chat-r2.json`、`reference-r2.json`、`sea-year.json`、`browser-r2.json`、`preview-r2.png` 和 `live-r2.json`。

## 复演

在母仓库根目录下进入解压目录启动。已运行的预览可直接打开上述地址。

```powershell
Set-Location 'D:\VscodeProject\Ocean\outputs\ai-history-preview-1205\cold-r2'
$env:OCEAN_AI_LOCAL_PREVIEW = '1'
$env:PYTHONPATH = (Resolve-Path 'backend').Path
python -B -m uvicorn server:app --host 127.0.0.1 --port 18464
```

真实模型验收使用本机项目后端获准的 `OCEAN_SELECTION_AI_ENDPOINT`（完整的聊天补全 URL）、`OCEAN_SELECTION_AI_MODEL`，以及供应方要求时的 `OCEAN_SELECTION_AI_KEY`。由配置保管人在启动进程前设置；密钥仅进入本机后端环境。使用已有额度。然后从本开发分支运行：

```powershell
python tools/check_ai_live.py http://127.0.0.1:18464
```

四轮均须同时通过模型回答正文与真实数据核对。负责人在本机审阅后明确批准上线，再安排与主线整合、青岛切版及校园访问复验。
