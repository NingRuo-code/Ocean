# 锋面关系与预测实验复现入口

本轮研究对应 #176。代码覆盖原生格网关系分析、历史与环境预测对照、锋面表示与属性消融、普通及残差三维卷积，以及论文图表生成。实验方案与事后补充实验分开记录，2024 年结果属于回溯研究。

## 环境与本地资料

使用 Python 3.11 或更新版本，安装 `tools/requirements-front-study.txt`。论文 PDF 导出脚本需 Windows 和 Microsoft Word；其他统计脚本不依赖 Office。图表默认使用 Microsoft YaHei，可按运行平台安装相应中文字体。

数据不随 PR 分发。研究者需自行取得许可并按 `build_front_relationship_data.py` 中的目录合同准备 2024 年 GFW v3 活动与在场 CSV、Xing V1.0 锋面位置与强度、NOAA 夜间 SST。原生格网、逐格预测、邻域缓存和模型仅保存在被忽略的 `outputs/`，不能上传仓库。

```powershell
python -m pip install -r tools/requirements-front-study.txt
python tools/build_front_relationship_data.py <data-root> <intensity-root> outputs/front-relations-20261205/native
python tools/analyze_front_relationships.py outputs/front-relations-20261205/native outputs/front-relations-20261205
python tools/run_native_front_prediction.py outputs/front-relations-20261205/native outputs/front-relations-20261205/prediction
python tools/run_native_front_component_ablation.py outputs/front-relations-20261205/prediction outputs/front-component-ablation-20261205
python tools/run_native_front_representation_baselines.py outputs/front-relations-20261205/prediction outputs/front-representation-baselines-20261206
python tools/run_native_conv_comparison.py
python tools/report_native_representation_conv.py
```

关系分析、渔具分析与论文生成的后续脚本依赖前序输出；请先阅读各脚本的输入定义。卷积与报告脚本沿用已登记的 `outputs/` 目录，必须在仓库根目录执行；会实际训练，不能作为轻量烟雾测试。卷积预处理额外需要约 1.4 GB 邻域缓存。旧 1° 动态表示实验保留在 `run_method_*`、`run_regional_*` 和相应报告脚本，与原生 0.05° 实验分别存放，不能混合指标。

论文构建使用 `build_front_relationship_paper.py`，最终润色使用 `polish_relationship_paper_final.py <source.docx>`，原稿由调用方提供。文档交付路径改为显式参数。最终论文还依赖关系图、补充实验图和已测量的地图性能图；这些材料未齐备时不应跳过检查交付。

## 已有结果与验证

聚合报告见 `docs/reports/front-study-20261206/results.md`，同目录 JSON 仅保留模型指标、逐折统计和区间，省略逐日统计与逐格记录。完整本地复算使用 `verify_native_front_prediction.py`、`verify_front_component_ablation.py`、`verify_native_front_representations.py` 和 `verify_native_conv_comparison.py`，需先生成对应缓存与权重。

不依赖真实资料的测试：

```powershell
python -m unittest discover -s tools/tests -p test_front_relationship.py -v
python -m unittest discover -s tools/tests -p test_method_improvement_experiments.py -v
python -m unittest discover -s tools/tests -p test_regional_ranking_experiments.py -v
```

三组共 17 项，检查球面几何、编码、条件模型、过去输入边界、配对周块抽样、未知目标和完整查询组。PR 准备期间重新执行通过，所有新增 Python 文件语法解析通过。全量训练没有为提交 PR 再次执行；此前的独立重算结果记录于研究方案与本地验证回执。

完整锋面 LightGBM 的共同目标 MAE 为 3.624903，历史与 SST 基线为 3.630736。残差卷积加入锋面后 MAE 从 3.680711 降至 3.662334；普通卷积增益区间跨零。卷积具有额外邻域输入，因此这是相同目标与时间边界下的管线对照。各季度训练支持不同，提升主要由 Q2 驱动；该结果不替代独立年份验证，也不表示渔业资源量变化。研究模型未接入线上预测。
