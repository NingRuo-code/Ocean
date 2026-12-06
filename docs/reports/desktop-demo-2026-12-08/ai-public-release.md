# AI 分析公网发行 · 2026-12-06

匿名访客可从侧栏「AI 分析」、窄屏「更多」或同域 `/#ai` 提问。查询支持已开放的 2024 年 366 天。DeepSeek 读取 Ocean 为本次问题取出的公开证据，用户可在每条回答下展开依据。

| 核验 | 结果 |
|---|---|
| 发行清单 SHA-256 | `449c83051e88e082bfa84e5d3d195477107c3036735a1a01fccee3cfe2894e63` |
| ZIP SHA-256 | `082f1b8334c84f20f323c9848e0e8fea2c57ae1b1a8866bcc38f6887f664a2ed` |
| 回退发行 | `7a63f0762816fc5a199926f13804235ef22eefbf446c7f0f14b1993847f1cd1f` |
| 公网真实问答 | 对照圈 3331 格实测 1,032.02 船·小时。追问同日主圈得到 6168 格，实测比预计低 23.53 船·小时。九月两圈首选格实测高于预计的天数分别为 13/30、6/20。南太平洋样点全球海温为 25.0 °C。四轮均返回模型在线。 |
| 公网 Edge | 1440×900 从首页进入，七轮回答与来源接口逐项对值，覆盖两正式圈、自由选点、切日、20/50/100 km。390×844 从「更多」进入同一页。 |
| 并发与访问 | 三个同时提问均建立响应，第四个获得 503。断开前三个请求后，新提问得到 6168 格。问答路径的 GET 和私人方案路径的 POST 均返回 403。 |
| 模型异常 | 打包应用以协议测试核验额度耗尽和模型断连时已有证据仍可查看。公网用实际可用额度完成正常请求。 |

重建时以回退发行的 ZIP 为输入，执行 `python tools/build_ai_analysis.py PARENT.zip NEW.zip --public`。对解压目录运行 `python tools/check_ai_analysis_chat.py RELEASE_DIR --public`。在公网入口执行 `python tools/check_ai_live.py BASE --output LIVE.json`，再用 `node tools/check-ai-page-scope.mjs BASE BROWSER.json` 核对界面与读数。

线上使用 Ocean 已登记的发行对。管理员可用 `sudo /usr/local/sbin/ocean-release rollback` 恢复上一版，随后从公网复查 `/api/release` 与 `/api/health`。切换前的代理规则与发行对已留存在服务器。模型凭据由服务端读取。
