"""Build a self-contained gallery and Feishu paste payload from accepted triples."""
from __future__ import annotations
import argparse
import base64
import hashlib
import html
import json
from pathlib import Path

LABELS = {'barh_1': '单系列横向柱状图', 'barh_n': '多系列横向柱状图', 'barv_1': '单系列纵向柱状图', 'barv_n': '多系列纵向柱状图', 'barv_stack': '纵向堆叠柱状图', 'barh_stack': '横向堆叠柱状图', 'line_1': '单系列折线图', 'line_n': '多系列折线图', 'scatter_1': '单系列散点图', 'scatter_n': '多系列散点图'}


def pretty(spec):
    return json.dumps(spec, ensure_ascii=False, indent=2)


def native_previews(directories):
    """Render unmodified Compact files in batches, reusing each Vega runtime."""
    import subprocess
    from concurrent.futures import ThreadPoolExecutor

    renderer = Path(__file__).with_name("render.mjs").resolve()
    script = """
        import fs from 'node:fs';
        import {renderNativePreviews} from './render.mjs';
        const jobs = JSON.parse(fs.readFileSync(0, 'utf8'));
        process.stdout.write(JSON.stringify(await renderNativePreviews(jobs)));
    """
    pending = []
    results = {}
    for directory in directories:
        source = directory / "compact.vl.json"
        output = directory / "compact.native.png"
        report = directory / "compact.native.json"
        if (report.is_file() and output.is_file() and
                output.stat().st_mtime_ns >= max(source.stat().st_mtime_ns, renderer.stat().st_mtime_ns)):
            result = json.loads(report.read_text(encoding="utf-8"))
            if result["status"] != "rejected":
                results[directory] = result
                continue
        pending.append(directory)

    def render(batch):
        jobs = [dict(source=str(d / "compact.vl.json"), output=str(d / "compact.native.png")) for d in batch]
        process = subprocess.run(["node", "--input-type=module", "-e", script], cwd=renderer.parent,
                                 input=json.dumps(jobs), stdout=subprocess.PIPE, text=True, check=True)
        return list(zip(batch, json.loads(process.stdout), strict=True))

    workers = min(4, len(pending))
    if workers:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for batch in pool.map(render, [pending[i::workers] for i in range(workers)]):
                for directory, result in batch:
                    (directory / "compact.native.json").write_text(
                        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    results[directory] = result
    return results


def review_gallery(run, out, rows):
    """Browse every accepted sample locally, with all three standalone specs."""
    import os
    import subprocess
    from collections import defaultdict

    native = native_previews([run / row["sample"] for row in rows])
    groups = defaultdict(list)
    for row in rows:
        directory = run / row["sample"]
        root = html.escape(os.path.relpath(directory, out))
        artifacts = [("Full", "full.vl.json"), ("Precision", "precision.vl.json"),
                     ("Compact GT", "compact.vl.json"), ("优化预览 JSON", "compact.preview.vl.json")]
        compact = json.loads((directory / "compact.vl.json").read_text(encoding="utf-8"))
        tables = compact.get("usermeta", {}).get("table_export", {}).get("tables", [{"id": "data"}])
        for table in tables:
            name = table["id"]
            label = name + " " if len(tables) > 1 else ""
            artifacts.extend([(label + "CSV", name + ".csv"), (label + "Markdown", name + ".md")])
        links = " ".join(
            f'<a href="{root}/{html.escape(name)}">{html.escape(label)}</a>'
            for label, name in artifacts if (directory / name).is_file()
        )
        precision = directory / "precision.vl.json"
        preview = directory / "precision.png"
        if precision.is_file() and (not preview.exists() or preview.stat().st_mtime < precision.stat().st_mtime):
            subprocess.run(["node", str(Path(__file__).with_name("render.mjs").resolve()),
                            "--precision-spec", str(precision), "--out", str(preview)], check=True)
        figures = []
        for label, name in (("Full 训练图", "chart.png"), ("Precision 回放", "precision.png"),
                            ("Compact 原生渲染", "compact.native.png"), ("Compact 优化预览", "compact.png")):
            result = native[directory] if name == "compact.native.png" else {}
            if result.get("status") == "rejected":
                reason = html.escape(" ".join(result["errors"]) or "渲染器未返回图片")
                content = f'<p class="error">无法原生渲染<br>{reason}</p>'
            elif (directory / name).is_file():
                content = (f'<a href="{root}/{name}"><img loading="lazy" src="{root}/{name}" '
                           f'alt="{html.escape(row["id"])} {label}"></a>')
                if result.get("warnings"):
                    content += '<details><summary>渲染提示</summary>' + html.escape(" ".join(result["warnings"])) + '</details>'
            else:
                content = '<p class="error">缺少图片</p>'
            figures.append(f'<figure><figcaption>{label}</figcaption>{content}</figure>')
        images = "".join(figures)
        groups[row["kind"]].append(
            f'<article><h3>{html.escape(row["id"])}</h3>'
            f'<p>{html.escape(row["data_family"])} · seed {row["seed"]}</p>'
            f'<div class="comparison">{images}</div><p>{links}</p></article>'
        )
    nav = "".join(f'<a href="#{html.escape(k)}">{html.escape(k)}</a>' for k in groups)
    sections = "".join(f'<section id="{html.escape(k)}"><h2>{html.escape(k)}</h2>'
                       f'<div>{"".join(cards)}</div></section>' for k, cards in groups.items())
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vega-Lite-DG · 样本审查</title><style>
body{font:15px system-ui;background:#f4f6fa;color:#172238;margin:auto;padding:2vw;max-width:1840px}
.comparison{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
@media(max-width:1100px){.comparison{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:580px){.comparison{grid-template-columns:1fr}}
.error,details{overflow-wrap:anywhere;color:#924409}
figure:nth-child(3) figcaption{color:#144e9c}
figure{margin:0;text-align:center}figcaption{font-weight:600;margin-bottom:10px}
figure a{display:block;margin:0}article{margin-bottom:18px}
article{background:white;padding:16px;border:1px solid #dde3ed;border-radius:10px;min-width:0}
img{width:100%;height:320px;object-fit:contain}p{color:#485977}
a{cursor:pointer;color:#125999;margin-right:.65em;line-height:2}
nav a{display:inline-block} h3{margin:0} h2{margin-top:2em}
</style>"""
    page += f'<h1>Vega-Lite-DG · {len(groups)} 个子类 · {len(rows)} 个样本</h1>'
    page += '<p>第三列直接渲染 Compact GT。第四列使用同一份 GT，补充配色、标签和布局等显示设置。点击图片查看原图。</p>'
    (out / "gallery.html").write_text(page + f"<nav>{nav}</nav>" + sections + "</html>", encoding="utf-8")


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--run', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--destination', default='https://aicarrier.feishu.cn/wiki/KGpowD0rZidn2xkqOwHcTGVAnWd')
    p.add_argument('--all-samples', action='store_true', help='Local review gallery with relative artifact links')
    a = p.parse_args()
    run, out = Path(a.run).resolve(), Path(a.output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(line) for line in (run / 'manifest.jsonl').read_text(encoding='utf-8').splitlines() if line]
    if a.all_samples:
        return review_gallery(run, out, rows)
    selected = {}
    for row in rows:
        selected.setdefault(row['kind'], row)
    if set(selected) != set(LABELS):
        raise ValueError('Expected one accepted example for every supported chart type')
    intro = '<p>原生 Vega-Lite 数据生产管线：独立采样数据与样式，支持单/多系列横向柱、纵向柱、堆叠柱、折线和散点，共 10 种图表结构。以下每类展示图像—完整绘图 Vega-Lite JSON—精简训练 JSON。图像由官方 Vega-Lite 编译器和 Vega 生成 SVG，再由 Resvg 转为 PNG。</p><p>精简 GT 只保留原始数值、类别、系列、图表类型、变量名称/单位，以及必要的分组、堆叠、非线性尺度、连接顺序与误差上下限。常规数据行使用 category/value 或 x/y，多系列增加 series；仅在对应维度实际对象重名时包含 category_id / x_id / series_id 科学身份，不包含平台内部 key、绘图坐标、像素位置、字体颜色、轴刻度、布局和审计元信息。默认线性尺度和可自动推断的绘图设置省略。</p><p>GT 按图中可见顺序排列 data.values，类别和系列通道使用 sort:null；同名对象分别保留 C/X/S 身份；单系列无图例不写 series，多系列无图例使用 Series 1、Series 2 等名称。类别型折线显示全部类别标签。完整绘图规格取消长文本截断，并对标题和标签换行、预留空间；精简 GT 先由 compact_display.render_spec 在副本中补充身份标签映射再重绘，显示表达式不进入训练 GT。实现位置：h.pjlab.org.cn:/mnt/shared-storage-user/mineru2-shared/users/wangxinhan/proj/data_generation/vsr_v1。</p>'
    chunks, cards = [], []
    for i, (kind, label) in enumerate(LABELS.items(), 1):
        row = selected[kind]
        data = (run / row['image']).read_bytes()
        image = 'data:image/png;base64,' + base64.b64encode(data).decode()
        full = json.loads((run / row['full']).read_text(encoding='utf-8'))
        compact = json.loads((run / row['compact']).read_text(encoding='utf-8'))
        codes = [pretty(full), pretty(compact)]
        body = (intro if i == 1 else '') + f'<h3>{i:02d} {label}（{kind}）</h3><p>样本：{row["id"]}；seed={row["seed"]}。图像、绘图 JSON、精简 JSON 如下。</p><p><img src="{image}" width="900"></p><p><strong>绘图 Vega-Lite JSON</strong></p><pre><code class="language-json">{html.escape(codes[0])}</code></pre><p><strong>精简 Vega-Lite JSON</strong></p><pre><code class="language-json">{html.escape(codes[1])}</code></pre><p> </p>'
        filename = f'{i:02d}-{kind}.html'
        (out / filename).write_text(body, encoding='utf-8')
        chunks.append({'kind': kind, 'id': row['id'], 'file': filename, 'sha256': hashlib.sha256(body.encode()).hexdigest(), 'image_sha256': hashlib.sha256(data).hexdigest(), 'codes': codes})
        cards.append(f'<section id="{kind}"><h2>{label}</h2><img src="{image}"><details><summary>绘图 Vega-Lite JSON</summary><pre>{html.escape(codes[0])}</pre></details><details><summary>精简 Vega-Lite JSON</summary><pre>{html.escape(codes[1])}</pre></details></section>')
    manifest = {'destination_url': a.destination, 'section': '合成示例', 'chunks': chunks, 'expected_images': len(chunks), 'expected_codes': 2 * len(chunks)}
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    document = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>原生 Vega-Lite · 可见顺序 GT</title><style>body{font:16px system-ui;max-width:1100px;margin:30px auto;padding:20px;background:#f5f7fb;color:#172238}section{background:white;padding:24px;margin:24px 0;border-radius:12px}img{max-width:100%;max-height:750px}pre{overflow:auto;font:12px monospace;max-height:600px;background:#eef2f7;padding:16px}summary{padding:12px;cursor:pointer}nav a{margin:0 12px 8px 0;display:inline-block}</style><h1>原生 Vega-Lite · 可见顺序 GT</h1>' + intro + '<nav>' + ''.join(f'<a href="#{k}">{v}</a>' for k, v in LABELS.items()) + '</nav>' + ''.join(cards) + '</html>'
    (out / 'gallery.html').write_text(document, encoding='utf-8')
    print(json.dumps({'examples': len(chunks), 'images': len(chunks), 'codes': 2 * len(chunks), 'gallery': str(out / 'gallery.html')}))


if __name__ == '__main__':
    main()
