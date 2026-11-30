# 8 道开发题的容量边界

这项诊断核实共同参考几何端点在 150vp 卡高能否保留完整内容。2×2 和 2×4 的卡宽分别是 150 和 300vp。每个标题、字段或动作用独立叶节点，沿用冻结内容中的标签、样值和单位。标题 12fp，主信息 20fp，辅助文字和按钮 14fp。计算使用冻结的两份 HarmonyOS 字体、行高 1.3、4vp 间距及 10vp 外边距。它只涵盖这次冻结程序允许的行列布局和参考字体测量。

## 计算依据

1. 枚举每段文字所有连续子串的字宽。这些阈值覆盖实际换行算法每一次比较。逐个阈值提交给同一测量器，保留可以完整显示文字的宽高组合。另用旧 37 题已冻结的独立换行实现核对每个叶节点的全部有效阈值前沿。
2. 允许任意行列嵌套、任意顺序和任意分宽，逐一组合不被更窄且更矮的方案取代的矩形。每个叶框右侧和底部各扩一个间距后，所有扩展叶框的面积和不超过扩展根框的面积。以各叶框最小扩展面积之和除以扩展根宽，可先得到更便宜的必要高度下界。超过 150vp 可以排除全部行列树。低于门槛则继续计算。
3. 分开计算三个条件，分别为保持输入叶序、标题独行、同实体字段与其动作集中在一棵子树。实体约束另与标题独行组合。取一棵达到最低高度的实体分组树，去掉证明用的自由列宽，送原共同端点按实际算法分宽、核字号、绑定和产物。该树失败时仍有其他分宽和树的可能。

## 复算

在脚本所在目录运行下列命令。`COMMON`、`SHARED` 分别指冻结的共同端点和规划输入保管目录，`STAGE`、`PILOT`、`OLD` 分别指原始阶段实现、原共同端点入口和 37 题证明脚本。证据表按相同输入重跑时逐字节校验。

```text
python dev8_capacity_bounds.py --common COMMON --shared SHARED --stage STAGE --private-out PRIVATE/certificates.private.json --public-out PUBLIC/dev8_capacity_bounds.json
python dev8_capacity_ownership.py --certificates PRIVATE/certificates.private.json --common COMMON --shared SHARED --pilot PILOT --private-out PRIVATE/owners.private.json --public-out PUBLIC/dev8_capacity_ownership.json
python dev8_capacity_crosscheck.py --certificates PRIVATE/certificates.private.json --common COMMON --shared SHARED --old-prover OLD --public-out PUBLIC/dev8_capacity_crosscheck.json
```

8 题里有 5 题的面积下界已超过卡高。另有 2 题在原共同端点已有成功原件。最后 1 题是宽卡，若每个实体及动作必须在同一子树内，乐观最小高度为 133vp，加上标题独行条件为 155vp。133vp 见证在原端点的实际分宽下仅以紧凑字号通过，未达标准字号要求。计算采用各题信息规划冻结时的实验样值，结论限于这些文字与组件协议。

### 单张宽卡的事后验证

额外将 133vp 见证中的每个子框宽度交给冻结几何实现，主题、发射、保真及最终出口均沿用原实现。该条件在标准字号下产生原生终件。正式宿主的首帧上，标题和 8 条信息完整可读，两处按钮却显示相同的省略文本，单看按钮无法区分用途。原件绑定和控件树中均保留两个完整动作。首帧采集为零点击。该结果单列于 `dev8_capacity_witness_frame.json`。

```text
python dev8_capacity_witness.py --vault VAULT --out VAULT/dev8_capacity_witness_20261130
python -m six_arms.packing_projection.dev8_capacity_witness_frame --vault VAULT --out PUBLIC/dev8_capacity_witness_frame.json
```

最后一条在 `cardgen-proto/exp/studies` 下运行，复核已登记的首帧、回读原件及转录。
