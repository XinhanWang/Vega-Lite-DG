# 面积图、直方图、热力图、气泡图和小提琴图

合成基线为 Vega-Lite-DG `8c53775`。Compact 依据 [Chart-Annotation-Studio ea04ea7](https://github.com/XinhanWang/Chart-Annotation-Studio/tree/ea04ea77e948b78bd3c09574c9ddc8e5e8d2a2f3) 的 `studio.js`、`bubble-layout.js` 和 `violin.js` 导出规则实现。合成和渲染不需要运行标注平台。

## 生成和回放

使用项目 README 的 Python、Node、字体环境。下列配置生成 64 个样本，其中 `violin_n` 有 7 个，其余 19 个子类各有 3 个。省略 `counts` 时仍采用原有类型集合。

```sh
python pipeline.py generate --config configs/statistical-extended.json --output runs/gallery
python build_gallery.py --run runs/gallery --output runs/gallery --all-samples
python pipeline.py validate --output runs/gallery
d=runs/gallery/samples/violin_split-000002
node render.mjs --full-spec "$d/full.vl.json" --out "$d/recovered.png"
node render.mjs --precision-spec "$d/precision.vl.json" --out "$d/precision.png"
python export_precision_tables.py "$d/precision.vl.json"
cmp "$d/chart.png" "$d/recovered.png"
cmp "$d/data.csv" "$d/precision-tables/data.csv"
cmp "$d/data.md" "$d/precision-tables/data.md"
```

打开 `runs/gallery/gallery.html` 并排查看 Full 训练图、Precision 回放、Compact 原生渲染和 Compact 优化预览。原生列将 `compact.vl.json` 直接交给 Vega-Lite，生成 `compact.native.png`。优化列渲染 `compact.preview.vl.json`，生成 `compact.png`。原生渲染的警告和失败原因写入 `compact.native.json`。原生列保留默认的刻度、配色和日期解析行为，即使渲染成功，也可能缺少优化列中的标签或标记。页面使用相对链接，移动时保留同级的 `samples`。Full 保存完整可重绘规格。Precision 使用共享的样式简化规则，允许透明度和字体默认值等视觉差异。Compact 只有一张表，`usermeta.table_export.tables` 为 `[{"id":"data","path":"/data/values"}]`。图片和预览样式均不进入该表。

## 指定参数

`counts` 指定生成数，`controls` 固定条件，`sampling.ranges` 和 `sampling.weighted` 控制区间和离散概率。所有类型都可指定 `profile`、`style` 和 `family`。各类专用的分布、矩阵或颜色模式与 `family` 表示同一个选择。下面的 JSON 可直接作为生成配置使用。

```json
{
  "seed": 42,
  "counts": {"area_stack": 1, "histogram_h_stack": 1, "heatmap_dd": 1, "bubble_nq": 1, "violin_split": 1, "violin_n": 1},
  "controls": {
    "area_stack": {"x_mode": "nominal", "baseline_mode": "dynamic", "series_count": 3},
    "histogram_h_stack": {"bin_mode": "unequal", "value_mode": "density", "distribution": "bimodal"},
    "heatmap_dd": {"matrix_mode": "correlation", "row_count": 7, "column_count": 7, "repeat_x": true, "empty_axis": "y"},
    "bubble_nq": {"orientation": "vertical", "color_mode": "continuous", "show_size_legend": false},
    "violin_n": {"series_count": 3, "category_count": 4, "orientation": "vertical", "statistics_mode": "box", "missing_series": true},
    "violin_split": {"statistics_mode": "partial", "contour_points": 18, "percent": true}
  },
  "sampling": {
    "ranges": {"histogram_h_stack": {"bin_count": [8, 14]}},
    "weighted": {"violin_split": {"orientation": [{"value":"horizontal","weight":1},{"value":"vertical","weight":2}]}}
  }
}
```

| 图族 | 参数和取值 |
|---|---|
| 面积图 | `x_mode` 为 `nominal`、`quantitative`。基线 `baseline_mode` 为 `zero`、`nonzero`、`dynamic`。`point_count` 为 5–24。`family` 可选已有折线族以及 `single_peak`、`multi_peak`。 |
| 直方图 | `bin_count` 为 4–24。`bin_mode` 为 `equal`、`unequal`。`value_mode` 为 `count`、`frequency`、`density`、`percent`。`show_values` 控制标签。 |
| 热力图 | `row_count`、`column_count` 为 3–10。`matrix_mode` 可选 `random`、`correlation`、`confusion`、`diagonal`、`cluster`、`gradient`、`hotspots`、`upper`、`lower`、`periodic`。`missing_rate` 为 0–0.6 的随机缺测或留空概率。`empty_axis` 为 `x`、`y` 或 `none`。`show_values` 控制数值标签。连续轴可指定 `bin_mode`。 |
| 气泡图 | `color_mode` 为 `none`、`series`、`continuous`。`show_size_legend` 和 `show_values` 至少一个为真。`bubble_qq` 的 `point_count` 为 4–30，其他布局支持 `category_count` 4–9 和 `missing_category`。双离散布局有 5 行，类别数控制列数。单类别和单离散布局的 `orientation` 为 `horizontal`（类别在 X）或 `vertical`（类别在 Y）。 |
| 小提琴图 | `category_count` 为 1–8。`orientation` 为 `horizontal`、`vertical`。`contour_points` 为每条轮廓 12–24 点。`percent` 控制真实量的百分比显示。`violin_1` 和 `violin_n` 可指定 `side` 为 `both`、`left`、`right`。`statistics_mode` 可选 `none`、`median`、`mean`、`quartiles`、`simple_box`、`box`、`bounds`（上下须及均值）、`partial`。 |

多系列面积图和直方图可指定 `series_count` 2–4。直方图和小提琴图共用 `distribution`，支持 `normal`、`uniform`、`lognormal`、`exponential`、`skewed`、`bimodal`、`multimodal`、`heavy_tail`。热力图和气泡图的离散轴支持 `repeat_x`、`repeat_y`。

## 多系列小提琴图

`violin_n` 使用 `usermeta.chartType="violin_grouped"`，每个类别内并排展示 2–4 个独立系列，可用 `series_count` 指定。横向图从上往下排列系列，纵向图从左往右排列系列。轮廓边界均相对类别中心归一化，因此同一轮廓的两个宽度字段可同号。仅非居中的统计行含 `center`，百分比换算不影响中心和宽度。

- `missing_series=true` 在首个类别中留出首个系列的位置，其他系列保持对齐。
- `repeat_series=true` 和 `repeat_category=true` 分别生成重名系列和类别，对应维度使用位置 ID 和标签表达式。缺系列或重名类别需要至少两个类别。
- 多系列和分裂图仅在观测顺序不足以恢复系列顺序时保留 `encoding.color.scale.domain`。Full 和预览始终固定调色板顺序。

## 小提琴图统计量采样

三种小提琴图均按整张图选择一次统计结构。默认权重如下。

| 模式 | 可见内容 | 概率 |
| --- | --- | ---: |
| `none` | 仅轮廓 | 25% |
| `median` | 中位数 | 15% |
| `mean` | 均值 | 10% |
| `quartiles` | 四分位区间 | 10% |
| `simple_box` | 四分位区间和中位数 | 15% |
| `box` | 完整箱线 | 20% |
| `bounds` | 均值和上下须 | 4% |
| `partial` | 仅一处统计项缺失 | 1% |

`partial` 以完整箱线为基础，从实际存在的小提琴中随机选一个，省略下须、上须或中位数中的一项。其余轮廓和统计值不变。自定义 `sampling.weighted` 覆盖默认概率，显式 `controls` 优先级最高。图库的 13 张样本按覆盖八种模式选取种子，小样本比例不代表默认概率。

## 小提琴图内部统计样式

普通、分裂、多系列小提琴图均可在 `controls` 中固定以下绘制选项，也可使用 `sampling.weighted`。先通过 `statistics_mode` 决定显示哪些统计量，样式仅作用于实际显示的统计项。例如 `{"statistics_mode":"box","box_style":"hollow","median_style":"point","whisker_style":"dashed"}` 绘制白底描边箱体、白色中位点和虚线须。

| 参数 | 可选值 |
| --- | --- |
| `box_style` | `line` 粗线、`hollow` 白底描边矩形、`filled` 深色实心矩形 |
| `median_style` | `tick` 长刻度、`point` 白色圆点 |
| `mean_style` | `circle` 深色圆点、`diamond` 深色菱形 |
| `whisker_style` | `solid` 实线、`dashed` 虚线 |

Full 和 Precision 在副标题中解释出现的统计符号。独立端点用短刻度标识。Compact 仍按标注平台的 `rule`、`tick`、`point` 投影，保留原始标题和缺失端点条件。改变样式不改变采样数据。使用 `configs/statistical-violin-styles.json` 可单独生成图库中的 13 个小提琴样本。

## 热力图和直方图的标签

Full、Precision 和 Compact 预览不使用显式 `transform`。区间标签通过共享比例尺将实际边界的中点定位到图中。热力图的显式缺测显示 `NA`，结构空白不显示标签，零值保留为 0。仅标注缺测时，文字层只包含缺测位置。

堆叠直方图显示数值时，按分箱和 `stack_order` 计算每段中心。文字层只保存非零段的分箱中点、堆叠中心和显示值。局部标签数据不进入 Compact 或科学表，`table_export` 仍指向 `/data/values`。从旧 Full 重新生成 Precision 时仅替换生成器已知的标签转换。

## 科学数据和验证

- 面积图逐行保留实际基线。堆叠直接沿用前一层已量化的上界。直方图按最终边界分箱，重叠分布各自归一，堆叠分布按全体样本归一。密度除以实际箱宽，量化可能使数值积分略偏离 1。
- 热力图按画面逐行导出。明确缺测的 `null` 用 NA 标注，空白位置没有观测行。位置冲突时逐轴生成 ID。气泡图用线性面积比例和带数值的大小图例或居中标签。检查实际场景图中的面积及校准依据。
- 小提琴图从同一批样本计算 Tukey 统计量和高斯核密度。按端点、局部极值和最大插值误差选点，左右独立。宽度按类别间距归一，分裂图的 `center` 为统计标记的偏移。百分比仅转换真实量。三套规格使用相同轮廓，密集网格与原始样本不写入 GT。
- 回归可设置 `STUDIO_ROOT` 为标注平台只读检出路径，以实际导入导出验证 JSON 顺序。测试还使用标注平台的面积图、稀疏热力图、重复标签和百分比气泡图样例。

```sh
VSR_TEXT_TEST_MODULES="$PWD/node_modules" STUDIO_ROOT=/path/to/Chart-Annotation-Studio \
  python -m unittest discover -s tests -p test_extended.py -v
```
