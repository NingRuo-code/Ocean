# 锋面简化表示与卷积管线的补充比较

用户于2026-12-06授权补做锋线标记、仅距离、完整表示对照，并在条件允许时补做卷积比较。本轮为既有2024回溯分析上的事后探索实验，保留旧结果与所有PPT，不改测试范围、不通过测试选模型。

固定数据为 `outputs/front-relations-20261205/prediction/prediction-data.npz`，SHA256 `6ae9f074e4de95b060af9b553db0eb80d63895fc02bb52ed5004e1b541b46a54`。目标为有AIS在场支持的未来原生格网努力量，输入截止目标日前5日，三时间折、共同400136测试格日，沿用冻结训练/验证日期及训练抽样。

## 简化表示

历史与SST17列不变，分别加入锋线二值标记、锋区二值标记、10km内二值近锋标记或连续log距离。完整原生锋面为5列距离/冷/暖/线/强度，来自旧实验；后4种新对照×3折×2seed共24fit。近锋10km阈值是固定简化对照，不称优化规则模型；锋区标记由原生冷/暖/线标记合并。固定LightGBM200树31叶L1等配置。

训练脚本 `tools/run_native_front_representation_baselines.py`；结果与原模型重载/独立CI验证在 `outputs/front-representation-baselines-20261206/`。正增量仍主要来自Q2，两个seed相同增量不计独立复制。

## 卷积比较

使用CPU PyTorch隔离依赖，普通Conv3D与Res3D各有无锋面版本，3折×4方法共12fit、seed42。原生3×3邻域、三个可用日期，通道为log努力量/log在场/SST及可选距离/强度/侧别；历史聚合与时空特征仍提供给融合回归头，所有缺失加掩码。邻域仅来自AIS在场格，未观测环境不伪填为实际值。与原文不同，本轮回归未来小时并用时间前推；不称原文ResNet3D复现。

Conv3D采用12通道、小型3D卷积块和全局池化，拼接历史统计后48单元回归头；Res3D增加同尺寸跳连；Softplus非负输出、L1损失、Adam0.001、batch1024、最多16epoch、验证MAE选checkpoint、patience4。训练样本与原seed42完全相同，归一化仅用训练统计。

卷积得到更多邻域输入，因此是同目标、同时间边界的管线比较，不是同信息纯算法归因。单seed、小模型固定预算，不能推断某网络普遍最优。空间尺度0.05°不同于原文1°，未取得原文多水层变量。源中心像元2048行独立对齐原特征，训练与测试原索引逐值验证；保存预测、checkpoint、epoch验证记录与缺失归一化信息。

脚本 `tools/run_native_conv_comparison.py` 与 `tools/verify_native_conv_comparison.py`；结果 `outputs/cnn-comparison-20261206/`。报告与一图一结论的独立PNG/SVG/PDF由 `tools/report_native_representation_conv.py` 生成至 `outputs/front-method-comparison-20261206/`。

CI统一1000次ISO周块seed42，未多重校正，为探索性区间。数据是表观捕鱼活动，不是资源量；覆盖29.10%、2024已开发和各季度训练支持不同的解释沿用原研究。测试得分不反写既有模型选择。
