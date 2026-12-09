# 生成、GT 与渲染约定

当前生成器为 `vega-lite-native/1.2`，GT 合约为 `compact-v3`。样本经过“数据/样式采样 → 完整 Vega-Lite → 精简 GT → 两份独立渲染 → 质量门 → 训练导出”。Matplotlib 与 VSR 原生图像不再参与新样本生成。

## 采样接口

```python
from generation import generate_chart
from adapter import build_pair

sample = generate_chart("line_n", 20261110, "runs/example/sample", {
    "point_count": 12,
    "series_count": 3,
    "x_mode": "categorical",
    "show_legend": False,
})
full, compact, source = build_pair("line_n", sample["config"])
```

`generate_chart` 只采样并保存 `config.json` 与 `sampling.json`，返回 `config`、`sample_seed` 和 `diagnostics`。它不创建图片。已有上述采样文件时拒绝覆盖。`build_pair` 不修改输入配置；完整 JSON 的 `data.values` 与 `source.rows` 是同一套观察。

`generation/controls.py` 声明九种图表、数据族和style profile。`vsr_samplers/` 静态保留原VSR纯采样函数，`vsr_text.py` 和 `words.txt` 保留文本与词表；`vsr_runtime.py` 绑定每样本独立Python Random/NumPy RandomState及已有纯RGB样式规则；`core.py` 整合显式控制、GT与坐标合约。不导入旧绘图、history、Matplotlib，不通过绘图反推观察数据。

| 控制 | 适用范围与含义 |
|---|---|
| `category_count` | 柱图类别数 |
| `point_count` | 折线每条线的点数；散点总点数 |
| `series_count` | `_1` 固定为 1；普通 `_n` 为 2–5；堆叠为 2–6 |
| `family` | 必须属于该类型在 `FAMILIES` 中声明的数据族 |
| `profile` | 声明的视觉 profile；`dense_scatter_family` 仅用于散点 |
| `x_mode` | 折线的 `numeric` / `categorical` / `temporal` |
| `stack_mode` | 纵向堆叠支持 `absolute` 和 `percent`，横向堆叠仅支持 `absolute` |
| `show_error` | 非堆叠柱图误差棒，布尔值 |
| `hatch` | 柱形纹理：null、`/`、`\`、`|`、`-`、`+`、`x`、`o`、`O`、`.`、`*` |
| `show_legend` | 是否显示图例，布尔值 |
| `x_inverted` / `y_inverted` | 坐标反向，布尔值 |
| `x_scale` / `y_scale` | `linear` / `log` / `symlog` / `sqrt`；数据与尺度必须兼容 |
| `reference_lines` | `[{"axis": "x"或"y", "value": 有限数值}]` |
| `style` | 样式字典覆盖 |

`scatter_n.point_count` 在 `4 × series_count + 4` 到 48 之间，表示所有系列合计。类别坐标必须使用线性位置尺度；对数轴要求有效正值，平方根轴要求非负值。无效组合明确报错，不隐式丢弃观察。

旧别名 `n_points`、`n_categories`、`n_series`、`style_profile` 仍可使用；与规范名冲突时拒绝。`max_attempts` 为旧配置兼容项，强制控制直接应用，新采样没有旧版拒绝重采样循环。参数含义和验证以 `generation/controls.py` 为准。

## GT 表与可见顺序

训练 GT 的 `data.values` 是实际读取顺序，不依赖隐藏的排序列表：

- 横向柱图：类别从上到下，组内柱子从上到下。
- 纵向柱图：类别从左到右，分组柱子从左到右。
- 堆叠柱图：类别从左到右，每组片段从上到下。
- 折线：x 从左到右，同一 x 的记录保持稳定系列顺序。
- 散点：x 从左到右，同 x 时 y 从上到下，完全相同的观察保留重复次数。

反向坐标按照实际屏幕方向计算上述顺序。原始 `row_id`、`series_index`、`point_index` 保留在完整规格与证据文件，不因排序重写身份。类别/系列/偏移的 nominal 或 ordinal 通道统一设置 `sort: null`，按 `data.values` 第一次出现顺序建立域。散点等图型沿用各自的离散通道规范。折线的离散位置通道使用 nominal，路径回退时允许显式 X 排序。数值轴反向属性属于可见语义，会保留在 GT。

通常，柱图每行是 `category/value/series`，折线和散点每行是 `x/y/series`。GT 不包含生产 ID、像素坐标、字体配色或原绘图区范围。必要的可重绘信息例外如下：

- 误差区间用 `lower/upper` 表示，GT 以柱图加原生 errorbar 图层重绘。
- 堆叠增加 `stack_order` 维护片段连接关系；异常基线或非普通正负累计堆叠改用显式 `start/end`，避免被重新堆叠成不同形状。
- 非单调折线路径在按可见 x 排序后，以 `path_order` 保留原连接。反向遍历但边相同的路径不必新增该列。
- 重复类别/系列保留原文，以 `category_id=C1…`、离散位置的 `x_id=X1…` 或 `y_id=Y1…`、`series_id=S1…` 区分实际对象；仅对应维度实际重名时整列加入。Renderer 在副本中生成 `labelExpr`，表达式不进入 GT。完整字段顺序、稳定工程 key 与旧字段迁移见 [GT 身份契约](gt-identity-contract.md)。

`normalize(full)` 构造 GT，`normalize(compact)` 幂等。`project_rows(full) == semantic_rows(compact)` 比较的是同一可见顺序下的观察、重复身份和必要连接信息。只有视觉样式变化而可见语义不变时，GT 才保持一致；改变坐标方向、图例可见性等会相应改变 GT。

## Precision V1

新生成样本使用 Precision V2。整数保留原值，普通浮点数最多两位小数，绝对值小于 1 的非零普通数和科学计数法数值最多四位有效数字。十进制中点向远离零的方向舍入。输出是 JSON 数值，去掉无意义的尾数和负零。离散标签、身份和记录顺序保持原值。

饼图和百分比堆叠按百分数的百分之一百分点量化，通过最大余数法分配尾差，每组恰好合计 100%。已使用比例值的图表仍用比例值存储，新生成的百分比饼图仍声明 `theta.format: ".4~p"`。堆叠柱的数据存储单位取决于数值轴实际显示的刻度格式。

普通观测允许舍入为同值。连续折线已有的互异横坐标、非零误差区间、箱线图的五数次序和 Tukey 围栏、堆叠的边界与径向量程均在舍入后校验。约束失败最多尝试四次确定性抽样。正常零基堆叠用已量化的段值计算共享边界。表中存在显式堆叠边界时，边界同时遵守精度限制。热力图、面积图和直方图由 Studio 支持，DG 原生管线不采样这些图表。

Full 渲染、Compact GT 与 Markdown、CSV 导出使用同一份量化后的科学数据。原始配置与抽样种子保留用于复核。生产流程默认启用该规则。`build_pair(..., precision_v1=True)` 保留其调用方式并启用当前规则。历史 Precision V1 全量重投影复用保存的 Full 观测数据。Compact-only 投影保留历史数值和格式。

显示百分号的数值轴以比例保存数据、轴域、刻度和相关绘图坐标，例如 `17.6%` 保存为 `0.176`，并用 `axis.format` 回放。刻度显示普通数值时保留原量纲，即使是堆叠柱或轴标题含 `(%)`。双轴分别判断。原生百分比格式已经使用比例，旧 Full 的百分号后缀和可识别的刻度查表由统一投影处理。

箱线图横向读取 `_render_axes.x_format`，纵向读取 `_render_axes.y_format`。格式应用于数值轴，五数统计、须线和离群点继续使用同一套比例值。

## 类别标签与隐藏图例

类别型及等间隔时间标签折线，完整规格会显式设置所有类别刻度。历史配置中的 `tick_positions` 或 `_render_axes.xticks` 稀疏子集不会覆盖完整类别集合。GT 同样列出全部类别并关闭自动标签省略。时间标签按相等日历周期占位，日期元数据不会擅自变成按实际时间差排布的连续轴。

无图例时，原始不可见名称不进入训练答案。系列按表中首次出现顺序命名为 `Series 1`、`Series 2`……；单系列也保留 `series: "Series 1"`。完整规格与 GT 都隐藏图例，`Series N` 作为答案中的约定身份，而不是伪造图片中存在的文字。显示图例时保留其真实名称和重复名称身份。

单点折线必须保留可见点标记，避免只有一条无长度线而看不到观察。标记子采样仅作用于图形标记，不删掉数据行或类别标签。

## 布局与渲染

`plot_layout.py` 根据点、柱端点、堆叠端点和误差上下限扩展安全坐标范围，为标记、线宽和端帽保留像素空间；已有足够的范围保持不变。非线性轴在变换空间计算边距。等比例散点通过扩大绘图区保持比例，无法合法映射的数据明确失败。每例的 `plot-layout.json` 保存调整证据。

`presentation.py` 将采样的字体、网格、线型、刻度和图例样式映射到 Vega-Lite。字体文件经 fontTools 读取真实元数据。`text_layout.py` 关闭默认截断，按词换行并增加留白；原始标题/变量名保留用于 GT 投影。全部类别标签显式保留，长标签仍需结合图像检查其可读性。

渲染使用固定版本的官方 Vega-Lite `compile`、Vega `View.toSVG()`，再由 Resvg 栅格化。完整与精简规格独立编译、渲染。字体来源为 `assets/fonts/` 与 `fonts.manifest.json`，输出记录保存文件哈希。

renderer 默认使用两个隔离 Node 子进程，每批最多十个样本，单批超时为 180 秒。失败批次拆分重试，成功结果保留。恢复时核对输入、运行环境、字体和输出 SHA-256；变化或缺失的输出重绘。常用参数为 `--workers`、`--chunk-size`、`--child-timeout-ms`、`--target-side`、`--resize-mode contain|stretch`、`--no-resume`。renderer 进程数独立于 Python 采样进程数。

## 质量门与训练导出

运行目录保存 `run.json`、候选 `generation-manifest.json`、`render-jobs.json`、`render-report.json`、`validation.json`、接受/拒绝清单与训练 JSONL。新生成的成功样本保存：

| 产物 | 用途 |
|---|---|
| `full.vl.json`、`chart.svg/png` | 完整规格与训练输入 |
| `compact.vl.json`、`compact.svg/png` | GT 与独立重绘 |
| `config.json`、`sampling.json`、`generation.json` | 可复查的采样参数、种子和控制 |
| `source.json` | 原始观察身份、可见顺序和能力记录 |
| `geometry.json`、`compact.geometry.json` 及缩放版本 | 实际场景图图元和坐标 |
| `plot-layout.json`、`text-audit.json`、`render-record.json` | 布局、文字与输出完整性检查 |

历史重投影仅继承源目录已有的 `sampling.json` 等历史证据，不会补造缺失的采样来源文件。

质量门检查两份官方 Schema、投影一致与幂等、场景图真实观察数量和重复次数、图像尺寸、有限坐标、缩放一致性、实际 SVG 文字、渲染警告及严重裁切。数据图元不能靠删除越界观察通过检查。完整与 GT 的视觉样式可不同，但类别、观察及连接信息必须一致。

`counts` 表示候选数。只有接受样本写入 `manifest.jsonl` / `train.jsonl`；拒收原因写入 `rejected.jsonl`。生成、渲染或验证失败会使命令返回非零。自动检查不能认证所有视觉可读性，也不代表复现了论文历史 800K 数据或未公开质量过滤器。

## 迁移与兼容

旧 VSR Matplotlib 生成器、PNG/像素标注、resize/anchor 打包、原生展示重放已移除。新运行不创建 `native.png`、`native.annotation.json`、`native_outputs/` 或 `native_packaged/`。`native.py.generate_native` 作为薄兼容入口委托 `generation.generate_chart`，其旧 `render` 参数不产生绘图行为。

旧运行配置中的 `native` / `postprocess_native` 可读取，启用时提示已移除并忽略。`--resume` 要求生成器版本、GT 合约和规范化配置均相同；旧版本运行使用 `reproject` 到新目录。重投影直接读取保存的 `config.json` 和可选 `presentation.native.json`，保留旧数据与可用展示快照，重新构建当前 JSON/图像。`--recover-native-presentation` 已不支持，不能重做 Matplotlib 捕获。

图族、文字与风格多样性来自原VSR实际采样规则及显式控制。参数层按实际原版采样oracle核对；相同生成器版本、种子、控制和资源可重现。完整类别标签、隐藏系列名、显式controls和原生布局是记录的合约扩展，不承诺Matplotlib/Vega像素一致。VSR 的设计归属与许可证保留在 `THIRD_PARTY.md` 和 `vendor/VSR/LICENSE`。

## 训练绘图精度规格

`precision.vl.json` 从 `full.vl.json` 的观测和绘图配置派生。数值投影及纹理剔除之后，
`precision_native.py` 用科学数据直接构建满足布局条件的柱、折线和散点。无法安全转换的结构继续走
显式布局精简流程。Full、Compact、抽样和原图渲染使用原有路径。
像素和透明度通常分别保留两位和三位小数，轴域、刻度位置和派生坐标按比例尺与画幅确定精度。
投影完成后统一删除生成器的纹理线段和符号图层以及其专用数据。派生的数值标签和其刻度映射一起更新。
饼图首尾角共同处理，雷达的闭合和堆叠方式保持原样。对仍有长尾的数值使用八位小数上限，
极小的非零数保留科学计数法，生成的表达式按字面量含义缩短。

规则柱以 `category`、`series`、`value` 和 nominal 轴绘制，分组使用 `xOffset` 或 `yOffset`。
只有按系列顺序分别累计正负值能恢复所有区段边界时，堆叠才用 `stack: "zero"` 和 `stack_order`。
百分比堆叠保留 V2 的数值和显示格式。误差棒与柱共用带 `lower`、`upper` 的观测，
规则端帽用 `errorbar`，分组误差棒沿用柱体的 offset 和观测表。不同端帽样式继续保留 rule 和 tick。
规则离散折线保留真实标签和明确顺序，数值折线和散点直接使用 `x`、`y`。
折返或重复位置需要明确路径时保存 `path_order`，局部标记和标签只保存被绘制的记录。
重名身份、非规则槽位、非标准边界及无法原生表示的位置继续使用显式布局。

原生布局和显式布局均保留根层语义表索引。新的主表以原观测顺序写入，导表在内存中恢复
类别顺序、系列顺序和可推导的堆叠区间，再调用原有 Compact 表投影。布局辅助列和局部标记表不进入导出。
规则轴上同名而位置不同的类别使用 `category_id`（柱图）或 `x_id`、`y_id`（折线）定位。
nominal 轴的标签读取对应的显示名称，分组和堆叠仍按类别身份计算。不等间距或不满足规则几何检查的规格保留显式坐标。

最后的样式精简会合并重复轴样式、清理关闭组件的样式和重复标题，以及在所有可见文字使用同一字体时
提取 `config.font`。普通位置编码的轴标题写入通道级 `title`。保留抑制自动标题的 `null`，
以及复合 mark 或标题冲突所需的轴级表达。
系列样式优先用固定 mark 属性，再用原生编码与比例尺。只有完整系列映射、有效点层和图例符号能原样恢复才进行转换。
可见图例的样式尺度在单绘图单元或多图层唯一通道消费者与已有图例符号（如 `symbolDash`、`symbolStrokeWidth`、`symbolType`、`symbolSize`）逐项一致时，
可统一为原生 `ordinal` 比例尺并删除冗余的图例符号表达式。多图层合并要求共享同一颜色绑定，且各层级的
`resolve.scale` 和 `resolve.legend` 都允许颜色及目标样式通道共享。观测系列超出比例尺域时保留条件编码的回退值。
多图层中局部点层的 `shape`、`size` 若在颜色图例中已有显式 `symbolType`、`symbolSize`
且互不干扰，可转为带 `legend: null` 的原生比例尺并配合 `resolve.legend.<channel>: "independent"`；
与颜色共享色标（如 `stroke`）或影响图例默认透明度的 `opacity` 以及可见性开关等无法保证图例等价的场景保留条件编码。
表达选择与序列化长度无关。简单且不涉及继承覆盖或配色映射的固定颜色写入 mark。
标签只有在实际文本能用原字段和格式复现时才改写为字段编码。定量文本使用六位小数默认精度并去尾零时，
只有有效数据范围内所有格式化结果均不出现千位分隔符，才把 `,~f` 统一为 `~f`。
标签行与主表逐行相符时共用主表；相邻装饰性文本层若仅因正负值位置（`baseline`/`dy` 或 `align`/`dx`）拆分且编码一致，
且有效类别域和绘制顺序可保持不变，可合并为单一文本层并用原生 `ExprRef`（`datum.<field> < 0 ? ... : ...`）表达。
合并后的观测与父表按绘制顺序逐行吻合时复用父表，顺序或覆盖范围不同时保留按原图层顺序拼接的局部数据。
存在显式绘制排序、堆叠或无法确定有效观测时保留独立标签层。
分类名称能表达完全相同的排序时，可省去实际绘图用的排序列。
离散轴的标签换行 `labelExpr` 统一规范化：单个标签替换采用简单三元表达式（`datum.value === '...' ? [...] : datum.value`），
多个标签替换只在能从内联行、显式 `scale.domain` 和轴刻度值确定有效字符串轴域，
且轴域不含 `Object.prototype` 危险键时采用字典查表回退（`({...})[datum.value] || datum.value`）。
含动态域、未知刻度值、变换或无法证明有效域完整时保留安全的 `indexof`。
`category_id`、`x_id` 等身份到显示名称的查表映射予以保留。

轻量视觉投影在这些语义与样式步骤之后运行。常规轴间距、刻度大小、网格线宽和外置图例间距可用 Vega 默认值。
固定尺寸图可省去等效的静态 `autosize`。画幅、字号和普通点大小以整数表示，线宽和透明度通常保留一位小数，
普通离散带宽比例保留两位。舍入不得使标记消失或合并可区分的系列样式。颜色、轴域、刻度、统计边界和文字格式
沿用原值。斜排标签保留必要的标签和标题距离，浮动图例保留定位及面板间距。只有共享位置尺度的有效类别域可
按首见顺序原样重建时，才用 `sort: null` 代替显式类别顺序。共享尺度的首个消费者须贡献完整首见域，
其余消费者须使用兼容绑定及保序子集。可能被编译器隐式过滤的无效观测、独立尺度或无法证明的域保留显式数组。
共享轴与图层分组区分缺省排序和显式 `sort: null`。科学行顺序不随表达变化。
扩展雷达图和极坐标柱图在全局首见顺序与逐系列类别顺序均与显式数组一致时使用 `sort: null`，
Precision 扩展回放按首见顺序解释，Compact 扩展校验继续使用显式数组。
离散位置轴的显式逆序数组与 `scale.reverse: true` 可联合改为 `sort: null` 并删除不必要的 `reverse`，前提是有效域首见顺序、
所有共享绑定和局部数据都能重建同样的位置，且垂直共享轴的有效网格不是虚线（无交叉网格或实线交叉网格均等价；虚线交叉网格、轴标签碰撞处理或无法核实的域消费者保留原配置）。
标准折线在没有会启用点的配置或 shape 编码时可省略默认 `point: false`；无覆盖时也可省略空线型数组。
箱线图末尾的空离群点层若没有被语义表索引、额外指南或尺度依赖，可以省略。扩展雷达和极坐标图使用其独立回放契约。

已有的 `$schema`、`title`、`width`、`height` 排在开头。各层依次排列数据、已有变换、标记、编码和子图层，
`resolve` 随图层结构排列，末尾依次为根层 `config` 和 `usermeta`。所有数组保持原顺序，包括记录、类别、图层和条件。
语义数据字段沿用 Compact 的键序。箱线图统计记录依次写入 `category`、`lower`、`q1`、`median`、`q3`、`upper`。辅助数据列和样式对象使用同一份 Precision 键序规范。
同一父层下的全部子层绑定完全一致时提升公共编码；存在零基准线等不参与类别编码的图层时，相邻且共享结构编码（`x`/`y`/`xOffset`/`yOffset` 及字段绑定的 `color`）的连续非基准线图层可归入公共子图层，
绝不让基准线错误继承类别编码；其余跨基准线共享同一名义轴的次级图层可省去重复的 `scale`、`axis` 和重复标题。完全相同的内联数据可共享父层作用域，
已索引的表继续由原视图持有。移除无配置的匿名层包装时，表路径随视图更新。
原生图的重复轴样式归到根层 `config.axisX`、`config.axisY`。共用同一比例尺且设置一致的图层可以共享
一份显式数值域和刻度标签表达式，每层保留各自的刻度值数组。同一通道内重复的轴标题只保留一份。
共享颜色图例的重复样式只保留一份，针对所有可见系列都返回同一值的生成器表达式改写成对应常量。
显式抑制自动标题的轴和图例设置会保留。对依赖动态表达式或已有变换的规格采用保守投影。
`usermeta.table_export` 的 JSON Pointer 指向 Precision 的实际表路径。导表器从已有图层、编码和数据重建可推断的
图种、轴模式、箱线图方向和轴标题。原生柱、折线、散点只在图种无法从绘图规格区分时保留语义提示。
无法从绘图标题恢复的科学表头单独保存。百分比饼图在扇区的 `encoding.tooltip.format` 声明比例格式，
导表时恢复 Compact 的 `theta.format`。零值饼图的索引表保留所有观测，扇区和标签在需要时使用局部数据子集。
雷达图和极坐标柱图按 `chartType` 进入扩展渲染路径，并直接导出其索引表。
原生柱、折线和散点的主表可省去可精确重建的别名，以及不影响实测导出顺序的排序辅助列。
未聚合、未堆叠的点和显式范围柱按每行生成标记，且没有提示框等依赖时，可省去逐行 `detail` 绑定和闲置的
`row_id`。折线与散点只在逐行精确等值时复用观测坐标。
单系列且无图例时直接保存固定颜色。系列名唯一时用 `series`，重名时保留 `series_id`。
可从类别名称及现有坐标映射恢复的位置可省去 `category_id`。严格单调的路径可复用坐标排序，
其余路径保留必要的顺序字段。导表时在内存中恢复 Compact 投影需要的辅助列。
按原有顺序逐行核对完整投影后，子层可以继承同一张父表。误差区间和端帽等相邻图层可以共用
一张包含所需字段的内联表。部分观测及独立索引的语义表各自保留。能保持绘制顺序和图例样式的同类相邻系列
可共用原生 mark，发生样式冲突、独立尺度或连接顺序不一致时保留分层。
无第二端点的独立绘图常量可用 `datum`，同一作用域中的无效轴样式和等效比例尺默认值可省略。
每次裁剪均核对恢复后的 Compact 语义规格与原投影一致。科学观测值和形成实际绘图的坐标保留来源精度。
折线采样可选 `temporal` 来生成月、季度或年份标签。保存后的 Full 和 Precision 将这类 X 轴标记为
`categorical`，按等间距显示原标签。Compact 和导表也使用同一套离散轴规则。
雷达和极坐标柱图保留 `chartType`（`radar` 或 `polar_bar`）及 `radarRender`。
标准 Precision 省略渲染器版本、默认半径、多边形网格和关闭的数值标签开关。
回放时以 v1 解释省略的版本。旋转角度通常保留三位小数，输出尺寸或类别标签对齐需要时保留更多。
雷达、极坐标柱和柱线组合图默认按最终 SVG 画布原尺寸回放。选择最长边缩放时，`extensionRender.targetSide` 保存目标尺寸。
使用以下命令可单独回放 Precision，包括重命名后的文件。缺少扩展配置的历史 Precision 需先重新派生。

```sh
node render.mjs --precision-spec PATH/precision.vl.json --out preview.png
```

批量验证分别记录 Vega-Lite Schema、编译诊断和扩展回放契约。标准 Vega-Lite 和仍使用
Vega-Lite 编译器的扩展规格都校验 Schema 并记录编译警告。雷达和极坐标柱由扩展渲染器校验
类别、观测、堆叠和回放配置，再解析生成的 Vega 规格。此路径的 Vega-Lite 编译警告不适用。
历史匹配直接读取保存的 Precision，逐表检查索引内的数据及导出的 CSV 和 Markdown。

对已有样本另行生成这份规格可运行

```sh
python3 drawing_precision.py runs/example/samples/barv_1-000000
python3 drawing_precision.py --tree runs/example/samples
```

`--tree` 递归查找 `full.vl.json`，在每个样本目录中原子写入对应的 Precision。

独立导出 Precision 的表格可运行

```sh
python3 export_precision_tables.py runs/example/samples/barv_1-000000/precision.vl.json
```

默认输出到同目录下的 `precision-tables/`，可用 `--out` 指定目录。导出只读取 Precision，
在内存里应用现有的科学列、表头与排序规则，再复用 CSV 和 Markdown 写入逻辑。Compact 表格继续由原入口生成。

完整规格仍是原图重绘来源，训练绘图规格允许亚像素级绘图差异。
