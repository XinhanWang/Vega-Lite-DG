# Vega-Lite-DG

面向“图表图像 → Vega-Lite JSON”的原生数据生成管线。Python 负责采样数据与视觉参数，直接构建 Vega-Lite JSON；唯一绘图链是 **Vega-Lite 6.5.0 → Vega 6.4.0 SVG → Resvg 2.6.2 PNG**。生成无需 GPU 或 LLM API。

每个样本对应三份主要产物：`full.vl.json` 是完整绘图规格，`chart.png` 是其实际渲染图像，`compact.vl.json` 是训练用 GT。训练 GT 不含显示排版。`compact_display.render_spec()` 派生 `compact.preview.vl.json`，再渲染为 `compact.svg/png` 用于显示核查；预览规格从不写入训练答案。

新生成的样本同时提供 `precision.vl.json`。它从保存的 `full.vl.json` 派生，先按字段含义缩短绘图坐标与样式数值，再裁剪绘图和导表均未使用的字段、共享作用域相同的配置。普通图及扩展图均可用单份 Precision 回放。清单的 `precision` 字段指向该文件。`train.jsonl` 继续使用 Compact GT。规则和已有样本的派生方法见 [管线约定](docs/pipeline-contract.md)。

在项目的渲染环境中，可直接用保存的 Full 规格重现 `chart.png`：

```sh
node render.mjs --full-spec runs/example/samples/line_1-000000/full.vl.json --out recovered.png
```

扩展图的完整规格还保存目标像素尺寸。原生图若需恢复指定尺寸的方形衍生图，可以传入 `--size`。雷达图的恢复使用项目内的极坐标渲染器。

## 支持范围

| 类型键 | 图表 |
|---|---|
| `barh_1` / `barh_n` | 单系列 / 分组横向柱状图 |
| `barv_1` / `barv_n` | 单系列 / 分组纵向柱状图 |
| `barv_stack` | 绝对值或百分比堆叠纵向柱状图 |
| `line_1` / `line_n` | 单系列 / 多系列折线图 |
| `scatter_1` / `scatter_n` | 单系列 / 多系列散点图 |
| `pie` | 饼图 / 环形图，百分比或绝对值 |
| `boxplot` | 横向 / 纵向多类别 Tukey 箱线图 |
| `area_1` / `area_n` / `area_stack` | 单系列、多系列、堆叠面积图 |
| `histogram_v_1` / `histogram_v_n` / `histogram_v_stack` | 纵向单系列、重叠、堆叠直方图 |
| `histogram_h_1` / `histogram_h_n` / `histogram_h_stack` | 横向单系列、重叠、堆叠直方图 |
| `heatmap_dd` / `heatmap_cc` / `heatmap_dc` / `heatmap_cd` | 连续色标热力图，后缀依次表示 X、Y 轴的离散或连续类型 |
| `bubble_qq` / `bubble_nq` / `bubble_nn` / `bubble_n` | 双数值、单离散加数值、双离散、单类别绝对大小气泡图 |
| `violin_1` / `violin_split` / `violin_n` | 普通、分裂、类别内并排的多系列小提琴图 |
| `candlestick` / `candlestick_line` / `candlestick_smooth` | 普通 K 线、叠加折线、叠加平滑曲线 |

[K 线生成、采样与双表导出](docs/candlesticks.md) 提供每类 5 张的样本配置。

[其他 20 个子类的生成参数和验证方法](docs/extended-charts.md) 包含条件采样配置和图库命令。

Pie 和 Box Plot 使用 `generation/summaries.py` 采样、`statistical.py` 构建原生 Vega-Lite。
统计 GT 接入现有 compact-v4、对象 mark 和预览投影流程：Pie 使用单层 arc，Box 使用三层预计算统计量和按需绘制的异常值层，
均可独立渲染；字段、顺序和精度约定见 [统计图说明](docs/statistical-charts.md)。
`configs/statistical-smoke.json` 和 `configs/statistical-diversity.json` 分别生成每类 20、100 张。

保留了数据族、样式配置、字体、配色、误差棒、柱形纹理、标记/线型、非线性与反向轴、参考线、等比例散点布局、长文字布局和质量检查。折线支持离散 X、离散 Y 或双连续轴，等间隔时间标签按离散 X 表示。所有可选数据族列在 `generation/controls.py`，每个图族的公式位于 `generation/bars.py`、`lines.py` 或 `scatter.py`。

**训练 GT 顺序按图型规范化。** 散点按画面从左到右、同 X 从上到下排序。柱图保留类别及组内可见顺序，纵向堆叠从下到上，横向堆叠从左到右。折线预览保留原始路径。连续轴折线在同系列发生画面 X 回退时写入 `path_order`，重复 X 不触发。带离散轴的折线按该轴检查回退和重复位置，并在需要时保留显式 `sort`、`x_id` 或 `y_id`。平滑曲线保留 `interpolate: "monotone"`，单点标记由预览补齐。

类别/时间标签折线强制显示全部标签，历史配置里稀疏的 tick 子集不会删掉类别。没有图例时，每个系列按首次可见顺序命名为 `Series 1`、`Series 2`、`Series 3`……；单系列同样使用 `Series 1`，GT 保持图例隐藏。可见图例保留原名称。

## 安装与运行

以下命令在开发机 Linux、Python 3.10、Node.js 22+ 环境执行。Python 和 npm 依赖分别记录在 `requirements.txt`、`package.json`。

```sh
cd /mnt/shared-storage-user/mineru2-shared/users/wangxinhan/proj/data_generation/vsr_v1
python3 -m pip install -r requirements.txt
npm install
python3 bootstrap.py
python3 pipeline.py generate --config configs/smoke.json --output runs/my_smoke
python3 pipeline.py validate --output runs/my_smoke
```

`bootstrap.py` 下载并校验 `assets/fonts/` 内的项目字体，写入字体家族、字重、字形与 SHA-256 的 `fonts.manifest.json`。已有相同字体可复用。字体元数据由 fontTools 读取，不依赖 Matplotlib。Schema 从已安装的 Vega-Lite 包读取。

服务器 Node 位于父目录 `.runtime/node` 时，管线会自动使用它；也可以传 `--node /path/to/node`。在新环境安装旧版 PyYAML 5.4.1 如需源码构建，应准备相应编译依赖；已部署环境可直接复用。

```sh
# 通用数值图任务预设，每个配置图型 50 个候选
python3 pipeline.py generate --config configs/production.json --output runs/my_production

# 保留原种子和任务数量的 VSR 命名预设
python3 pipeline.py generate --config configs/production_vsr.json --output runs/my_vsr

# 相同版本、相同配置的断点恢复
python3 pipeline.py generate --config configs/production.json --output runs/my_production --resume

# 用历史运行保存的采样数据重新构建当前规格与图像
python3 pipeline.py reproject --source runs/old_run --output runs/reprojected
```

原生与扩展生成器默认使用同一个通用多样性规划器。历史文件名继续作为任务预设。显式范围、任务权重和可复现规则见 [采样配置](docs/sampling-policy.md)。雷达和柱线组合由扩展生成器生成，默认各 50 张。

```sh
node generate_chartarena_extensions.mjs configs/chartarena-extensions.json runs/my_chartarena_extensions
```

扩展图的 `chart.png` 默认按最终 SVG 画布原尺寸保存。需要固定最长边时，可在扩展生成配置中设置 `"extension_raster_mode": "fit"`，尺寸由 `target_side` 指定。

雷达和极坐标柱的完整源规格保存在 `full.vl.json`。原图和预览也分别保存可直接交给 Vega 的 `full.vega.json` 与 `compact.preview.vega.json`。Compact 用 `usermeta.chartType` 区分 `radar` 和 `polar_bar`，并保留共享径向量程。
柱线组合图的 Compact 在顶层保存柱数据，在折线图层保存线数据。支持单柱单线、多柱单线、单柱多线和多柱多线。每种组合都支持共享 Y 或独立双 Y。扩展配置生成数字渲染图。结构、数值和表格路径详见 [ChartArena 扩展说明](docs/chartarena-scan.md)。

每张训练图在 `compact.vl.json` 的 `usermeta.table_export.tables` 列出表 ID 和 JSON Pointer。共享转换器按这些路径分别写出 `<id>.md` 和 `<id>.csv`，保留轴标题替换。独立库及固定提交见 `vendor/vega-lite-table-export/UPSTREAM`。图中百分数存小数，仅标题含 `%` 时保留数值刻度原值。箱线图将五数统计和每个离群点分别存表，Full 和 Compact 均不写显式 `transform`。

新运行必须使用空目录。不要在同一输出目录并发运行。`--resume` 会检查生成器版本、GT 合约和配置指纹，防止混合不同语义的样本。历史版本需用 `reproject` 写入新目录；它读取已保存的 `config.json` 与可选展示快照，不重新采样。

只准备重新投影的 JSON、稍后渲染时，以下独立渲染命令使用开发机 runtime；普通安装可将 `../.runtime/node` 换为 `node`：

```sh
python3 pipeline.py reproject --source runs/old_run --output runs/reprojected --prepare-only
../.runtime/node render.mjs --input runs/reprojected/render-jobs.json --out runs/reprojected/render-report.json --target-side 1036
python3 pipeline.py validate --output runs/reprojected
```

## ChartArena scan

使用 [scan 配置](docs/chartarena-scan.md) 生成中文和英文数值图，默认中文概率为 50%。
柱图、折线图、饼图和柱线组合图的数值标签概率为 25%。

## 控制采样

`controls.all` 为通用设置，同名 `controls.<类型>` 优先。例子中的隐藏图例与类别折线均可直接强制：

```json
{
  "seed": 20261110,
  "counts": {"line_n": 8, "barh_n": 8},
  "controls": {
    "all": {"show_legend": false, "profile": "publication_clean"},
    "line_n": {"point_count": 12, "series_count": 3, "x_mode": "categorical", "family": "oscillating"},
    "barh_n": {"category_count": 6, "series_count": 3, "show_error": true, "hatch": "/"}
  },
  "workers": 2,
  "target_side": 1036
}
```

常用控制包含 `category_count`、`point_count`、`series_count`、`family`、`profile`、`x_mode`、`stack_mode`、`show_error`、`hatch`、`show_legend`、`x_inverted/y_inverted`、`x_scale/y_scale`、`reference_lines` 与 `style`。适用类型、取值和兼容别名见 [管线约定](docs/pipeline-contract.md)。无效的类型组合会明确报错。随机性使用每样本独立种子，同一生成器版本、种子、控制项和字体资源得到相同配置。

## 模块入口

| 文件/目录 | 职责 |
|---|---|
| `pipeline.py` | `generate` / `validate` / `reproject` CLI 与调度 |
| `generation/` | 原VSR静态纯参数函数、完整词表、样式规则、独立随机源与原生合约整合 |
| `adapter.py` | 原生数据与视觉参数转完整 Vega-Lite |
| `ordering.py`、`compact.py` | 可见顺序、最小 GT、观察投影 |
| `presentation.py`、`plot_layout.py`、`text_layout.py` | 字体/图例、绘图区、完整文字布局 |
| `workflow/` | 配置、文件读写、质量门与训练导出 |
| `render.mjs` | 官方编译、独立子进程渲染、几何证据与恢复 |

原 VSR 的 Matplotlib 绘图、原生 PNG/标注生成、resize/anchor 打包与重放链已移除。`native.py` 仅为旧 Python 调用提供兼容入口；旧配置中的 `native` / `postprocess_native` 不再生成额外图像，启用时会提示弃用。已有历史文件由 `reproject` 读取，不会被覆盖。自1.2起静态移植VSR的完整纯参数规则，按实际原版采样器核对数值、文本及关联；完整类别显示、隐藏系列命名、显式控制和Vega布局作为有记录的差异，不承诺跨渲染器像素一致。

## 验证与产物

```sh
# 普通安装
VSR_TEXT_TEST_MODULES="$PWD/node_modules" python3 -m unittest discover -s tests -v

# 开发机使用父目录 runtime 与 npm 包
PATH="$PWD/../.runtime:$PATH" VSR_TEXT_TEST_MODULES="$PWD/../node_modules" python3 -m unittest discover -s tests -v
```

测试覆盖九种图表、全部声明的数据族、强制控制、禁用 Matplotlib 导入时的确定性、实际 SVG/场景图中的类别和记录顺序、完整类别标签、隐藏图例命名、重复观察、特殊折线路径、堆叠与误差几何、历史配置重投影和恢复版本限制。缺少 Node、Vega 包或字体时，相关集成测试会明确 skip；不能将带 skip 的本地结果视作完整渲染验证。

新生成的成功样本保留完整/精简 JSON、SVG/PNG、`config.json`、`sampling.json`、`source.json`、`generation.json`、几何文件、`plot-layout.json`、`text-audit.json` 和 `render-record.json`。历史重投影仅继承源目录已有的 `sampling.json` 等历史证据，不会补造。运行级 `validation.json` 记录接受/拒绝情况；训练读取 `manifest.jsonl` / `train.jsonl` 中的接受样本，失败记录在 `rejected.jsonl`。拒收非零时命令返回非零。

自动质量门核对官方 Schema、语义投影、真实观察数量、重复行、坐标与缩放、文本完整性和严重裁切；它不能证明所有文字都无相互遮挡。完整约定与边界见 [docs/pipeline-contract.md](docs/pipeline-contract.md)。

## 2026-11-11 样式恢复与独立 SVG 字体

字体与样式恢复阶段版本为 `vega-lite-native/1.1`，当前采样版本为 `vega-lite-native/1.3`。旧版本保存的配置可用 `reproject` 投影到新目录；不同采样器版本不能混用 `generate --resume`。原 16 个基准字体文件维持采样池，新增字形文件仅服务于同家族粗体/斜体，不改变基准字体抽样权重。

`render.mjs` 导出完整与精简 SVG 时调用 `font_embedding.py`：遍历所有文字角色，校验实际字形、字体哈希和许可，写入 `@font-face` data URI 与许可元数据；保留可选择和搜索的 `<text>`。Resvg 从 SVG 自带字节加载字体，关闭系统字体加载。`--rasterizer sharp` 因尚未实现相同的字体隔离契约而明确拒绝。未获许可、缺字、缺少实际字形或不支持的字体声明会明确报错。

DejaVu/Noto 采用字形子集；URW 保持原字节并附完整上游源码归档和 AGPL 声明，因此使用 URW 的 SVG 明显更大。SVG 中的版权元数据属于字体分发所需信息；不需要网络或本机字体路径来显示。字体角色的请求、真实匹配与剩余差异见 `usermeta.presentation.font_roles` 以及 SVG `vsr-font-licenses` 元数据。

实施前对照：`docs/style-diversity-baseline-20261111.md`、`docs/svg-font-baseline-20261111.md`。实际统计、渲染图库与隔离字体证据汇总见 `docs/style-font-delivery-20261111.md`。

在开发机运行包含实际字体渲染的回归检查：

```sh
PATH="$PWD/../.runtime:$PATH" VSR_TEXT_TEST_MODULES="$PWD/../node_modules" VSR_FONT_INTEGRATION=1 python3 -m unittest discover -s tests -v
```

## VSR 数据与文本分布恢复（2026-11-11）

当前生成器版本为 `vega-lite-native/1.3`。原九类默认生产继续使用 `generation/vsr_samplers/` 的九类原版纯参数函数和 `generation/vsr_text.py`：原 family 权重、数量分段、图类尺度分布、族内全部公式与分支、排序、多线共享基曲线、多散点局部族混合、随机舍入、标题模板、轴标题缺省、系列名及完整词表均保留。数据和标题的默认逻辑不再使用1.0/1.1的均匀族采样和12指标固定标题模板。旧版本的验证记录保留为历史证据。

每个样本使用独立 Python Random 和 NumPy RandomState；生产无需Matplotlib，不运行旧脚本或读取history。可显式指定counts、family、profile等controls。显式 `stack_mode=percent` 仍保证段值总和100；默认只生成 absolute 普通堆叠；旧配置显式 percent 仅保留历史兼容。全部类别标签显示、隐藏图例系列按可见顺序编号、SVG内嵌字体和恢复/重投影继续保留。

同版本恢复使用 `generate --resume`；1.1及更早的保存配置使用 `reproject` 到新目录，避免混采。修改前清单见 `docs/vsr-alignment-baseline-20261111.md`，数值和文本移植说明见 `docs/vsr-numeric-restoration-20261111.md`、`docs/vsr-text-restoration-20261111.md`，实际对照与交付证据见 `docs/vsr-alignment-delivery-20261111.md`。


## Compact-v4：语义 GT 与预览分离

保留观察数值、可见类别/系列名称、语义标题与单位、分组/堆叠/误差区间、非线性尺度及必要的路径/堆叠顺序。颜色通道的字段分组关系不是装饰，不能删除；只删除具体颜色范围。重复标签保留原文字，使用 `category_id` / `x_id` / `series_id` 字符串表达独立身份，编码引用身份字段。隐藏的单匿名 Series 1 删除重复系列列及颜色通道。

移除字体、画布尺寸、轴/图例排版、刻度选择、标签表达式及旋转、背景、具体颜色、单点折线的可见性补丁。预览从语义 GT 的深拷贝派生默认显示设置；数据表及行序完全相同。严格的 v4 规范校验和幂等规范化拒绝混入 v3 显示字段；历史 v3 可显式解码用于迁移审计。

只清理历史 GT、完全不重画 full 的入口：

```bash
python3 pipeline.py reproject --source runs/old_run --output runs/new_compact_v4 --compact-only
```

这一路径复制保存的 full/config/source/PNG/SVG/geometry 等证据，逐文件验证 SHA-256，重新生成 compact、预览规格及训练 JSONL；不调用采样器或渲染器。旧 compact 图像不以当前名称复制，以免误认为新 GT 的渲染结果。运行报告明确标记预览未渲染，并只验收复用的 full 图像；普通 generate/reproject 仍实际渲染 full 与 compact-preview。当前 GT 合约是 compact-v4，与采样器版本独立；旧运行不能直接 generate --resume 混入新 GT。

验收与剩余边界见 docs/compact-v4-delivery-20261111.md 和 docs/compact-v4-independent-audit-20261111.md。

Vega-Lite output uses object marks (`{"type":"bar"}`). Unit views follow `title → data → mark → encoding → other keys`; layered views follow `title → data → encoding → layer → other keys`, including nested layers. Absent keys are skipped. Assistant JSON in `train.jsonl` preserves this order. Historical string marks are accepted and normalized; observation values are preserved and hash serialization remains independent.

Shared semantic channels live in the layered target's top-level `encoding`; layer encodings contain overrides such as error interval endpoints. Output syntax follows the [unified GT template](https://aicarrier.feishu.cn/docx/S5yKdnAPoobj5Zxdi2Ych9sLnSG).


### Native error bars (2026-11-12)

Compact-v4 error intervals use exactly `mark: {"type": "errorbar"}`, not hand-built `rule` layers. `lower` and `upper` remain absolute numeric endpoints, not error lengths; the bar value and observation order are unchanged. Vertical bars override `y`/`y2`, horizontal bars override `x`/`x2`. Grouped bars inherit the shared series color and category offset; stacked errors use `stack: null` on the interval axis so absolute endpoints are not accumulated again. Cap styling is a display default, not part of the semantic GT. Full presentation specs may still contain primitive rules for their original rendering.

Projection version is `3.0.2`; sampler version and compact-v4 contract stay unchanged. Existing runs with older projection versions cannot be resumed into this revision. Use a fresh `generate` output directory for new production (or explicitly `reproject` historical full specs).

## 2026-11-12 GT 身份字段统一

投影版本 `3.1.0`。`category_id=C1…`、`x_id=X1…`、`series_id=S1…` 按实际对象首次可见顺序分配；只在对应维度重名时导出。显示原文不变，数值/顺序字段先于 `series`，`series_id` 最后。旧 `*_instance` 在导入时迁移；训练 GT 不保存 `labelExpr`。新版本不能续写旧投影运行目录，请生成新目录。详见 [统一契约](docs/gt-identity-contract.md)。


## Encoding channel order

Serialize every view and layer with position channels before visual channels: `x → y → xOffset → yOffset → x2 → y2 → theta → theta2 → radius → radius2 → longitude → longitude2 → latitude → latitude2 → color → other channels`. Omit absent channels; preserve the relative order of other channels. For grouped bars this gives `x → y → xOffset/yOffset → color`. Only encoding object key order changes; channel definitions, observations and rendering semantics are preserved.

## Ordinary vertical and horizontal stacks (2026-11-13)

`barv_stack` writes each category bottom-to-top; `barh_stack` writes categories top-to-bottom and segments left-to-right. Segment amounts remain scientific values, with cumulative boundaries preserved by `stack_order` or explicit `start`/`end`. The annotation UI needs N+1 clicks for N segments and shares boundaries through undo, reload, recalibration and edits. New production uses absolute stacks only. See [stack annotation contract](docs/stack-annotation-contract.md).


2026-11-16：散点导出自动规范化；折线仅在真实路径 X 回退时保留 path_order，重复 X 不触发；逆向数值 X 保留 scale.reverse:true，回退的离散 X 保留显式位置顺序。详见 docs/point-line-contract.md。

### ChartArena 多样性批量生产

`configs/chartarena_200.json`、`configs/chartarena_1000.json`（也可用
`configs/chartarena_1000_mp.json`）及 `configs/chartarena_30000.json` 按七个大类分配样本。
它们共用 ChartArena 通用多样性策略和 Precision V2，生产种子独立于审查种子。

```sh
python3 tools/generate_chartarena_mp.py --config configs/chartarena_30000.json --output runs/v1
```

批量入口在同一目录汇总原生和扩展图，逐分片校验和提交，已提交的分片可用同一命令继续。
默认同时运行 16 个原生分片与 6 个扩展分片，原生分片各用 2 个生成进程和 3 个渲染进程。
训练清单 `train.jsonl` 的图像路径相对于输出根目录。通过校验的图型数量达到配置后写出
`validation.json`，补生成前的拒收候选保留在 `rejected.jsonl`。
