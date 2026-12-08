# ChartArena 数值图合成配置

`configs/chartarena-scan.json` 用于柱图、折线图、散点图、饼图和箱线图。
`configs/chartarena-scan-extensions.json` 用于雷达图和柱线组合图。

扩展样本在 `samples/<id>/full.vl.json` 保存原图规格。`data.values` 保存径向观测，`usermeta.radarRender` 保存雷达渲染器版本、变体、半径、角度、网格和数值标签设置。尺寸、字体、配色、线宽、填充和图例配置随完整规格保存。训练图从保存后读回的完整规格渲染。雷达图和极坐标图同时保存可直接交给 Vega 的 `full.vega.json`，对应预览为 `compact.preview.vega.json`。

`compact.vl.json` 是训练 GT。`compact.preview.vl.json` 独立派生自训练 GT，扩展生成器同时输出审查站使用的 `compact.preview.vega.json`。恢复原图可执行 `node render.mjs --full-spec PATH/full.vl.json --out recovered.png`。已有 `extensionRender.targetSide` 的样本按记录的尺寸回放。更早的定尺寸样本可通过 `--size` 传入原运行配置的尺寸，并使用原运行的字体环境。历史雷达完整规格的文件名是 `full.vega.json`。

```sh
python3 bootstrap.py --with-cjk
python3 pipeline.py generate --config configs/chartarena-scan.json --output runs/scan-native
node generate_chartarena_extensions.mjs configs/chartarena-scan-extensions.json runs/scan-extensions
```

这两个文件是曾用于 ChartArena 审查的任务预设，继续沿用原有文件名、种子和任务数量。生成使用与其他配置相同的通用多样性规划器。任务权重、范围覆盖和显式控制见 [采样配置](sampling-policy.md)。

## 雷达结构与输出分辨率

普通和填充雷达的 Compact GT 使用 `mark.type: "line"` 与 `usermeta.chartType: "radar"`。极坐标柱使用 `mark.type: "bar"` 与 `usermeta.chartType: "polar_bar"`。各变体共享 `x.sort` 类别顺序和 `y.scale.domain` 径向量程。没有径向轴标题时省略 `encoding.y.title`。多系列通过 `encoding.color.field: "series"` 区分。堆叠极坐标柱使用 `y.stack: "zero"`，并通过量化的 `encoding.order` 绑定各类别内从 1 开始的 `stack_order`。`usermeta.table_export.tables` 中的 `data` 指向 `/data/values`，经统一流程生成 `data.md` 和 `data.csv`。

先采样维度数，再按原权重在允许的系列数候选中采样。4–8、9–15、16–23 和 24–36 维分别最多允许 8、6、4 和 3 个系列。填充雷达最多 4 个系列且轮廓闭合。堆叠极坐标柱至少有 2 个系列，各维度的堆叠总值受 `radial_max` 约束。极坐标柱跳过闭合、点标记、虚线和线宽的采样。折线雷达仍可采样闭合和非闭合形式。若配置的权重没有可用的系列数，采样会报出维度及子类约束。

数值标签的基础概率由 `sampling.label_probability.radar` 配置。按维度数与系列数的乘积 `N` 调整。

| 数据点数 | 基础概率系数 |
| --- | ---: |
| `N ≤ 24` | 1 |
| `24 < N ≤ 48` | 0.5 |
| `48 < N ≤ 72` | 0.2 |
| `N > 72` | 0 |

获准显示的数值标签按数据位置排版，和径向刻度或已放置的数值标签相撞时省略该处数值。径向刻度、类别名和多系列图例始终保留。极坐标柱的数值标注沿各柱自身的角度定位。

权重来自对服务器中 100 张 ChartArena 扫描印刷雷达原图的观察，属于起始近似。原图保留折线、填充雷达、分组极坐标柱和堆叠风玫瑰，所有系列绘制在单一极坐标系中。径向量程在样本间采样，同一张图的各维使用共享量程。

扩展图默认按最终 SVG 画布原尺寸导出 `chart.png` 和 `compact.png`，与原生图的主图产物一致。`target_side` 仍为采样器提供刻度密度预算。设置 `"extension_raster_mode": "fit"` 可按 `target_side` 做最长边缩放，规格会保存相应的 `extensionRender.targetSide`。PNG 通过 `pHYs` 保存 200 DPI。

## 柱线组合图

柱图和误差棒继承顶层 `data.values`，折线图使用自己的 `data.values`。顶层 `encoding` 提供公共的 `x`、`y` 和 `color`。误差棒的 `y` 和 `y2` 分别绑定 `lower` 和 `upper`。由 `mark.type` 区分角色，行记录保留 `series`。

单轴图按柱图、可选误差棒、折线图的顺序平铺，双轴图通过 `resolve.scale.y: "independent"` 让折线使用独立的 Y 编码。仅在双轴且有误差棒时，将柱图和误差棒放入同一个图层组，共用左轴。多柱系列保留 `xOffset`，嵌套时由组内图层继承，系列顺序通过 `sort: null` 和记录首次出现顺序表达。Compact 省略默认线性比例尺，保留对数等非默认比例尺的类型和参数。

表 ID `bars` 指向 `/data/values`，`lines` 指向折线实际所在的 `/layer/<index>/data/values`。折线索引在单轴且有误差棒时为 2，其余结构为 1。导出的 Markdown 和 CSV 使用这些表的原始行顺序、值和轴标题。

含百分号单位的轴使用 `.4~p`，表中以小数保存百分比，例如 12.34% 存为 0.1234。普通指标按语义保留整数或 1～2 位小数。配色、柱宽、间距、折线线型、点标记、图例摆放、轴和网格外观、数值标注、字体与画幅在 Full 中采样。分组较密时每个类别只标注一根柱，以给数字留出间距。

柱和线分别采样 1～3 个系列，较少系列更常出现。共享及独立 Y 轴默认等权，可在 `sampling.weighted.combination.dual_axis` 配置任务比例。类别数从 4～18 中采样，误差棒的默认采样概率为 0.2。清单记录每张图的系列数、Y 轴模式、误差棒、趋势族和样式配置。

本地 ChartArena 的扫描印刷组合图用于参考数字制图风格、数值范围和单位。标题、轴标题、类别和系列名使用与其他图型相同的中英文词库和文本采样器，可独立于数值主题。柱与线的系列名在同一词样本内去重，轴标题保留对应轴的单位。趋势包括上升、下降、周期波动、局部峰值、突变、平稳和正负交叉。
