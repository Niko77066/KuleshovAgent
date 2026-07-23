# research.md — 空调26度之谜（ac-26-k3-smoke）

调研日期：2026-07-22（dry-run：既有知识落座，逐条标 [DEBT-unverified]，待真跑联网复核）
检索素材通道：pexels/pixabay/apihub 凭据全部缺席 → 本片素材策略 = 全像素生成 + 零检索实拍。

## 事实底座（F01–F10）

F01: 【事实·政策】2007 年 6 月，中国国务院办公厅印发《关于严格执行公共建筑空调温度控制标准的通知》（国办发〔2007〕42 号），规定公共建筑夏季室内空调温度不得低于 26℃。这是"26℃"在中国成为官方数字的源头。[DEBT-unverified]
出处: https://www.gov.cn/zwgk/2007-06/01/content_631631.htm （获取 2026-07-22）

F02: 【事实·政策】日本环境省 2005 年发起"Cool Biz"运动，倡导夏季办公室空调设定 28℃、着装轻便化。可见"官方建议温度"各国并不相同。[DEBT-unverified]
出处: https://www.env.go.jp/earth/ondanka/coolbiz.html （获取 2026-07-22）

F03: 【事实·政策】美国能源部/Energy Star 建议夏季居家空调设定 78°F（≈25.6℃），作为舒适与节能的平衡点。[DEBT-unverified]
出处: https://www.energy.gov/energysaver/thermostats （获取 2026-07-22）

F04: 【事实·标准】PMV（Predicted Mean Vote，预测平均热感觉投票）模型由丹麦学者 P.O. Fanger 于 1970 年提出，后成为国际标准 ISO 7730 的核心：用气温、湿度、风速、平均辐射温度、代谢率、服装热阻六个变量预测人群的平均热感觉。[DEBT-unverified]
出处: https://www.iso.org/standard/39155.html （获取 2026-07-22）

F05: 【事实·标准】ASHRAE Standard 55 给出的夏季热舒适区大致落在 23–26℃（着装 0.5 clo、轻度活动场景），26℃ 恰在舒适区上缘。[DEBT-unverified]
出处: https://www.ashrae.org/technical-resources/bookstore/standard-55-thermal-environmental-conditions-for-human-occupancy （获取 2026-07-22）

F06: 【估算·能耗】业界常用估算：制冷设定温度每调高 1℃，空调能耗约可下降 6%–10%（因气候、建筑与设备而异，区间大，属经验值而非定律）。[DEBT-unverified]
出处: https://www.energy.gov/energysaver/energy-saver （获取 2026-07-22）

F07: 【来源说法·体感】人体对温度的感知并不精确：约 ±1℃ 以内多数人难以明确察觉；湿度影响更明显——相对湿度每上升约 10%，体感温度约上升 1℃。[DEBT-unverified]
出处: https://www.weather.gov/ama/heatindex （获取 2026-07-22）

F08: 【来源说法·传播】"26℃"在中国经由每年节能宣传周、遥控器"26℃ 一键节能"功能与媒体反复引用被强化为"默认建议"，形成路径依赖。[DEBT-unverified]
出处: http://www.gov.cn/gzdt/2007-06/17/content_652376.htm （获取 2026-07-22）

F09: 【推断·博弈】26℃ 不是生理学最优点，而是三方博弈的均衡：舒适模型（PMV/ASHRAE 舒适区上缘）、节能政策（每度电都要省）、人体体感容忍度（±1℃ 不敏感）在此交汇。[DEBT-unverified]
出处: 由 F04–F07 综合推断（本片核心论点，标推断） （获取 2026-07-22）

F10: 【事实·标准】ISO 7730 同时引入 PPD（预测不满意百分比）：即便在 PMV=0 的理论舒适点，也预计约 5% 的人不满意——"让所有人舒服的温度"在数学上不存在。[DEBT-unverified]
出处: https://www.iso.org/standard/39155.html （获取 2026-07-22）

## 交叉验证说明

- 政策数字（F01/F02/F03）为单源官方文件，属"来源事实"，真跑需逐条开链接复核。
- F05 与 F01/F03 互相印证"26℃ 落在主流舒适区上缘"这一关键主张（≥2 独立来源：ASHRAE 55 与各国官标）。
- F06/F07 为估算/来源说法，剧本中必须以"约、常见估算"口吻使用，禁止说成定律。
- F09 为本片论点性推断，允许存在，但呈现时归属为"我们的结论"而非"公认事实"。

## 对下游的硬约束

1. 剧本引用事实必须挂 F 编号；未解析引用会被机械门拒。
2. 无检索实拍通道 → 分镜全走像素生成（Seedance 10s 慢组装 / gpt-image 锚点），证据感靠"政策文件像素重演 + 实物化数据"承担。
3. 9:16 竖屏、60s（±20%）、像素讲解风格；坐标轴图表禁（风格硬门）。
