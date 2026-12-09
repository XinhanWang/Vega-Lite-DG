# Precision GT 表达规范化整改

此次使用表达一致性专项审计的 171 份图库 GT 作基线，覆盖 57 个子类，每个子类 3 个样本。整改仍在原来的 Full → Precision 流程中执行。统计只比较同一个 Full 输入的投影，不混用不同版本保存的 GT。

## 规则与实际命中

| 表达 | 图库前后分布 | 条件与样本 |
|---|---:|---|
| 可见位置轴标题 | 轴内 18 → 0，通道级 329 → 347 | 普通 mark 的无冲突标题移到位置绑定。 `boxplot-horizontal-injected/01` 的 `/layer/0/encoding/x/axis/title` 移至 `/layer/0/encoding/x/title`。 |
| 隐藏轴标题 | 轴内 `null` 18 → 0，通道级 `null` 0 → 18 | 同一箱线图 `/encoding/y/axis/title:null` 变为 `/encoding/y/title:null`，分类标题仍关闭。复合误差棒及冲突时保留需要的标题。 |
| 名义位置通道的 sort | 显式数组 78 → 50，`null` 75 → 103 | `line_1-temporal/01` 的 `/encoding/x/sort` 从显式数组变为 `null`，`line_1-temporal/02` 已为 `null`。其他消费者只能是同一绑定下的保序子域。 |
| 逐系列样式 | `strokeDash` 为 1 个 scale、11 个 condition，前后一致 | 条件与 scale 的选择改为安全性优先，移除了序列化长度判据。无可见图例时，已证明的同系列映射统一到 scale，等值的映射提升到固定 mark。图库中没有新增可转换的映射实例，构造的等价输入测试覆盖这两条规则。 |
| 常规数值文本格式 | `,~f` 9 → 2，`~f` 13 → 20 | 对有效数据中的每个值按 D3 的六位定点精度和去尾零规则检查。 `combination-1-1-0-0/03` 的 `/layer/0/layer/1/encoding/text/format` 从 `,~f` 改为 `~f`。 `combination-1-2-0-0/02` 有四位数（最大绝对值 1354），保留分隔符。 |
| 默认点开关 | 显式 `false` 26 → 7 | 19 个标准折线实例删除，含 `combination-1-1-0-0/02` 的 `/layer/1/mark/point`。有实际点开关、shape 推导或配置覆盖则保留。剩余 7 个属于雷达渲染器。 |
| 空线型数组 | `[]` 53 → 11 | 42 个标准折线实例删除，含 `combination-1-1-0-0/01` 的 `/layer/1/mark/strokeDash`。剩余 11 个属于雷达渲染器。有效非空线型保留。 |
| 固定颜色与覆盖颜色 | 被覆盖的 `mark.color` 23 → 0，直接 `encoding.color.value` 48 → 41 | 18 个箱线中位线和 5 个饼图文字各删一项被覆盖颜色。 `pie-absolute-donut/01` 只删除 `/layer/1/mark/color:"#111827"`，实际白色仍由原编码决定。7 个无继承或图例歧义的常量迁至 mark，例如 `line_1-numeric/01`。 |
| 空异常值图层 | 6 → 0 | `boxplot-horizontal-none/01` 和 `boxplot-vertical-none/01` 等删除尾部 `/layer/5`。摘要表仍指向 `/data/values`，其他指针路径不变，旧 Precision 仍可识别。 |

反例 `line_n-category-x/01` 保留显式 `sort`。折线与局部点层具有分别编写的 X 绑定，单独改为 `null` 会改变合并后的 X 域顺序。当前实现也不会为了排序改写科学数据行顺序。

下表中的 JSON 只展示变更属性及必要的外层键。

| 样本、字段 | 基线 | 整改后 |
|---|---|---|
| `boxplot-horizontal-injected/01`，须线的 X | `{"axis":{"title":"Tasman Count","domain":false}}` | `{"title":"Tasman Count","axis":{"domain":false}}` |
| `line_1-temporal/01`，X 的分类顺序 | `{"sort":["2018","2019",…,"2042"]}` | `{"sort":null}` |
| `line_1-numeric/01`，固定颜色 | `{"encoding":{"color":{"value":"#8c85de"}}}` | `{"mark":{"color":"#8c85de"}}` |
| `combination-1-1-0-0/02`，折线标记 | `{"type":"line","point":false,"strokeWidth":2.7,"strokeDash":[]}` | `{"type":"line","strokeWidth":2.7}` |

`line_n-numeric/01` 依然使用 `/encoding/strokeDash` 的 ordinal 映射。 `line_n-numeric/02` 和 `/03` 保留 `/layer/0/encoding/strokeDash` 的条件及图例符号设置，原因是点层和图例可共同消费这些属性。当前图库的其他样式编码也保持原有分布，包括 strokeWidth 条件 18 个、size 条件 8 个和尺度 3 个、shape 条件 7 个和尺度 3 个、opacity 条件 50 个。无可见图例且所有映射相同这一分支由等价输入测试验证；带可见图例的 shape、size、strokeDash 仍需已有符号映射逐项吻合。线宽、透明度和多层图的图例没有这种证明时保留原条件。

## 前后大小与耗时

当前图库 171 份，84 份 Precision JSON 实际发生变化。三项统计如下。

| 指标 | 基线 | 整改后 | 变化 |
|---|---:|---:|---:|
| 实际 JSON 文件字节 | 1,032,275 | 1,021,806 | −1.01% |
| 紧凑 UTF-8 JSON 字节 | 566,597 | 560,808 | −1.02% |
| Token | 207,069 | 204,700 | −1.14% |

Token 使用 Youtu-Parsing-Omni tokenizer（Hugging Face tokenizers 0.22.2，词表文件 SHA-256 `e52d9fde6e5d39b19bec0df6b1a6f4ebe32cd99db6b3f8c08192c0bf3ed49061`），输入为紧凑 JSON，无特殊 Token。逐子类绝对数及表达分布记录在本地回归目录下的 `metrics-by-subtype.csv` 和 `metrics.json`。

同一进程中交替测量基线与整改后的 Precision 生成及序列化，预先读入 171 份 Full，分别测量 8 次。整批中位数 0.986 秒 → 0.991 秒，约 +0.50%。该计时包含 Python 投影和 JSON 序列化，Full 采样、PNG 渲染及磁盘写入不在计时中。

## 验证

- 用固定种子重新生成 57 个子类各一份，Full、Compact 和 Compact preview JSON，以及 Full、Compact PNG 前后逐字节一致。Precision PNG 与 CSV、Markdown 导表亦逐字节一致。
- 当前 171 份中的 84 份变化样本使用 `render.mjs --precision-spec` 独立回放，与已有图库 PNG 逐字节一致。171 份均通过 Schema 和二次投影幂等检查。
- 当前图库与两批归档合计 513 份，以及 57 份独立种子输入，批量前后 PNG 和导表全部一致。归档和独立种子也通过 Schema 和幂等检查。空点层删除后消失了其原有的空域诊断。
- 启用 Vega 渲染和字体集成后，完整套件 333 项通过。
- 构造等价输入覆盖轴标题两种位置、固定颜色两种位置、缺省/显式点和空线型、显式/首见类别顺序、隐藏及可见图例样式表达、阈值附近的数值分组及历史空箱线图层。复合误差棒和分类顺序反例有独立断言。

最终规则记录在 [pipeline-contract.md](pipeline-contract.md)。本地验证材料含前后规格、回放结果、指标和测试日志，位于 `runs/precision-expression-fix.S3E6IX/`。
