# K 线图

| 类型键 | 图形 | Compact 图层 |
| --- | --- | --- |
| `candlestick` | 普通 K 线 | rule + bar |
| `candlestick_line` | K 线与均线折线 | rule + bar + line |
| `candlestick_smooth` | K 线与平滑均线 | rule + bar + line，使用 monotone 插值 |

## 生成与查看

使用仓库的 Python、Node 和字体环境，在新的输出目录中生成每类 5 张图。

```sh
python pipeline.py generate --config configs/statistical-candles.json --output runs/ohlc
python build_gallery.py --run runs/ohlc --output runs/ohlc --all-samples
python pipeline.py validate --output runs/ohlc
```

打开 `runs/ohlc/gallery.html`，每行显示 Full 训练图、Precision 回放、Compact 原生渲染和 Compact 优化预览。可从单份 Precision 重新导出表格。

```sh
d=runs/ohlc/samples/candlestick_smooth-000002
python export_precision_tables.py "$d/precision.vl.json"
for name in data.csv data.md lines.csv lines.md; do cmp "$d/$name" "$d/precision-tables/$name"; done
```

## 条件采样

下面的配置生成两张混合实体 K 线图，每张图叠加 4、7、10 个交易日的均线。

```json
{
  "seed": 42,
  "counts": {"candlestick_line": 2},
  "controls": {
    "candlestick_line": {
      "x_mode": "nominal", "family": "oscillating", "body_mode": "mixed",
      "period": 4, "series_count": 3, "integer": false, "percent": false
    }
  },
  "sampling": {"ranges": {"candlestick_line": {"candle_count": [30, 45]}}}
}
```

沿用公共 `profile`、`style`、`sampling.weighted` 和 `sampling.ranges`。可在 `controls` 中固定下列选项。

| 参数 | 含义 |
| --- | --- |
| `candle_count` | 12 至 60 个交易日 |
| `x_mode` | `nominal` 等距工作日、`temporal` 按日历间距、`quantitative` 交易序号。日期跳过周末，未处理交易所节假日 |
| `family` | `rising`、`falling`、`sideways`、`oscillating` 控制随机过程的漂移或均值回归，允许局部反向波动 |
| `body_mode` | `solid` 实心、`hollow` 空心、`mixed` 涨空跌实。绿色系表示收盘未低于开盘，红色系表示下跌 |
| `integer`、`percent` | 整数 OHLC、百分比轴。两者同时启用时 OHLC 按整数百分点取整，GT 存比例，均线可含小数 |
| `series_count`、`period` | 仅限复合图。1 至 3 条收盘价简单移动平均线，首个周期为 2 至 5，每多一条增加 3 个交易日。仅输出完整窗口 |

## 科学表与绘图

主表 `data` 位于 `/data/values`，按时间递增存储 `x, open, close, high, low`。平级图层共享 X 编码和 Y 比例尺。影线跨越 low 与 high，实体跨越 open 与 close。Full 和 Precision 通过原生条件描边与填充表现涨跌。零高度实体的描边显示十字星或一字线。

复合图的 `lines` 表位于 `/layer/2/data/values`，单线记录 `x, y`，多线追加 `series` 并保留系列颜色编码。Compact 仅保存绘制点、必要编码和表路径。预览会补充默认配色和实体样式。平滑插值只影响绘图，表中没有插值生成的额外点。

### 日期可见精度

真实时间轴采用标注平台的[时间轴规范](https://github.com/XinhanWang/Chart-Annotation-Studio/blob/ea04ea77e948b78bd3c09574c9ddc8e5e8d2a2f3/docs/point-line-contract.md#时间轴)。例如轴上显示 `Jun 12`，OHLC 和均线表均保存 `"06-12"`。轴上显示完整日期时保存 `YYYY-MM-DD`。Full、Precision、Compact 和导出的 CSV、Markdown 使用相同的日期值。刻度稀疏时仍保留每个观测点。等距交易日的 nominal 轴保留原始标签。

Compact 只保留时间字段及 `temporal` 编码。Full、Precision 和 Compact 预览在各自的无年份数据表中用 `utc:'%m-%d'` 解析月日，用 `%b %d` 显示刻度。只有渲染阶段使用内部参考年。跨闰日或跨年时，生成器在轴上明确显示完整日期，以保留真实日历间距。

所有新增类型的 Precision 复用原有视图、图层、编码和样式的字段排序规则。`config` 与 `usermeta` 放在末尾，内联数据列沿用 Compact 顺序，确保导出的表头一致。
