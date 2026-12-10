# -*- coding: utf-8 -*-
"""
DLMS/COSEM 规范 PDF -> Markdown 转换器 v3
针对 DLMS UA 彩色书排版（正文10pt / 表格8pt / 标题11pt）：
  - 页眉页脚按坐标剔除
  - 标题按字号+编号识别；章号单独成行时与标题合并
  - 内嵌位图按 bbox 导出 PNG，并在原位置插入 Markdown 图片引用
  - 落在图片区域内的散落文字（图形标签）剔除，避免污染正文
  - 连续 8pt 多列行按 x0 聚簇还原为 Markdown 表格
  - 按一级章节拆分输出
"""
import os
import re
import sys
import fitz

HEAD_TOP = 62.0
FOOT_TOP = 762.0
H_MIN = 10.8
COL_TOL = 7.0
DOTS = re.compile(r'[\.\u2026]{4,}')

HDR_PAT = re.compile(r'(DLMS/COSEM Architecture and Protocols|DLMS User Association|'
                     r'DLMS UA 1000-\d|\d+/\d{3}$|^©|Copyright 1997)')
CHAP_PAT = re.compile(r'^(\d{1,2})\s+(\S.*)$')
NUM_PAT = re.compile(r'^\d{1,2}$')
ANYNUM_PAT = re.compile(r'^\d{1,2}(?:\.\d+)*$')
SEC_PAT = re.compile(r'^(\d{1,2}(?:\.\d+)+)\s+(\S.*)$')
ANNEX_PAT = re.compile(r'^Annex\s+[A-Z]\b', re.I)


def clean(t):
    t = DOTS.sub(' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def in_box(r, bboxes):
    cx = (r.x0 + r.x1) / 2
    cy = (r.y0 + r.y1) / 2
    for b in bboxes:
        if b.x0 - 3 <= cx <= b.x1 + 3 and b.y0 - 3 <= cy <= b.y1 + 3:
            return True
    return False


def page_elements(page, pno, img_rel_dir, out_dir):
    imgs = []
    for k, info in enumerate(page.get_image_info()):
        b = fitz.Rect(info['bbox'])
        if b.y1 < HEAD_TOP or b.y0 > FOOT_TOP or b.width < 80 or b.height < 40:
            continue
        rel = f'{img_rel_dir}/p{pno + 1:03d}_{k + 1}.png'
        abs_ = os.path.join(out_dir, rel)
        os.makedirs(os.path.dirname(abs_), exist_ok=True)
        try:
            pix = page.get_pixmap(clip=b, dpi=130)
            pix.save(abs_)
        except Exception:
            continue
        imgs.append((b, rel))
    boxes = [b for b, _ in imgs]

    els = []
    for b, rel in imgs:
        els.append(dict(kind='img', y=b.y0, x=b.x0, text=f'![图]({rel})'))

    for blk in page.get_text("dict")["blocks"]:
        if blk["type"] != 0:
            continue
        block_lines = []
        for ln in blk["lines"]:
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if not spans:
                continue
            x0, y0, x1, y1 = ln["bbox"]
            if y0 < HEAD_TOP or y0 > FOOT_TOP:
                continue
            if in_box(fitz.Rect(ln["bbox"]), boxes):
                continue
            text = clean("".join(s["text"] for s in ln["spans"]))
            if not text or (HDR_PAT.search(text) and len(text) < 70):
                continue
            bold = any('Bold' in (s['font'] or '') for s in spans)
            block_lines.append(dict(x0=x0, y0=y0, x1=x1, y1=y1,
                                    size=max(s["size"] for s in spans),
                                    bold=bold, text=text))
        if not block_lines:
            continue
        big = max(l["size"] for l in block_lines)
        def _numbered(t):
            return bool(ANYNUM_PAT.match(t) or SEC_PAT.match(t)
                        or (CHAP_PAT.match(t) and len(t) < 110))
        if big >= H_MIN or (all(l["bold"] for l in block_lines)
                            and _numbered(block_lines[0]["text"])
                            and len(block_lines[0]["text"]) < 130):
            for l in block_lines:
                els.append(dict(kind='head', y=l["y0"], x=l["x0"], text=l["text"]))
            continue
        if big <= 8.6 and all(l["size"] <= 8.6 for l in block_lines):
            for l in block_lines:
                els.append(dict(kind='small', y=l["y0"], x=l["x0"], y1=l["y1"], x1=l["x1"], text=l["text"]))
            continue
        merged = ""
        for l in block_lines:
            if merged.endswith('-') and not merged.endswith(' -'):
                merged = merged[:-1] + l["text"]
            else:
                merged = (merged + ' ' + l["text"]).strip()
        els.append(dict(kind='para', y=block_lines[0]["y0"], x=block_lines[0]["x0"], text=merged))
    els.sort(key=lambda e: (round(e['y'], 1), e['x']))
    return els


def heading_level(text):
    if ANNEX_PAT.match(text) and len(text) < 120:
        return 1
    m = SEC_PAT.match(text)
    if m and len(text) < 130:
        return min(m.group(1).count('.') + 1, 4)
    m = CHAP_PAT.match(text)
    if m and len(text) < 110 and m.group(2)[0].isupper():
        return 1
    if len(text) < 70 and (text.isupper() or text in ('Foreword', 'Introduction', 'Bibliography')):
        return 2
    return 2


def is_l1(text):
    if ANNEX_PAT.match(text) and len(text) < 120:
        return True
    m = CHAP_PAT.match(text)
    return bool(m and len(text) < 110 and m.group(2)[0].isupper())


def count_cols(rows):
    xs = sorted(r['x'] for r in rows)
    cols = []
    for x in xs:
        if not cols or x - cols[-1] > COL_TOL:
            cols.append(x)
        else:
            cols[-1] = (cols[-1] + x) / 2
    return len(cols)


def to_table(rows):
    xs = sorted(r['x'] for r in rows)
    cols = []
    for x in xs:
        if not cols or x - cols[-1] > COL_TOL:
            cols.append(x)
        else:
            cols[-1] = (cols[-1] + x) / 2
    if not 2 <= len(cols) <= 8:
        return None
    grid = []
    for r in rows:
        idx = min(range(len(cols)), key=lambda i: abs(r['x'] - cols[i]))
        if grid and abs(grid[-1]['y'] - r['y']) < 6:
            grid[-1]['c'][idx] = (grid[-1]['c'].get(idx, '') + ' ' + r['text']).strip()
        else:
            grid.append({'y': r['y'], 'c': {idx: r['text']}})
    if len(grid) < 3:
        return None
    multi = sum(1 for g in grid if len([v for v in g['c'].values() if v]) >= 2)
    if multi < 2:
        return None
    n = len(cols)
    filled = sum(1 for g in grid for v in g['c'].values() if v)
    if filled < len(grid) * n * 0.35:
        return None
    out = [[g['c'].get(i, '') for i in range(n)] for g in grid]
    md = ['| ' + ' | '.join(c.replace('|', '\\|') for c in out[0]) + ' |',
          '|' + '|'.join([' --- '] * n) + '|']
    for r in out[1:]:
        md.append('| ' + ' | '.join(c.replace('|', '\\|') for c in r) + ' |')
    return md


def convert(pdf_path, out_dir, first_body=14, img_rel='images'):
    doc = fitz.open(pdf_path)
    os.makedirs(out_dir, exist_ok=True)
    all_pages = [page_elements(doc[i], i, img_rel, out_dir) for i in range(doc.page_count)]

    pre = ['# 封面与目录', '']
    for els in all_pages[:first_body]:
        for e in els:
            pre.append(('### ' if e['kind'] == 'head' else '') + e['text'])
            pre.append('')
    with open(os.path.join(out_dir, '00.封面与目录.md'), 'w', encoding='utf-8') as f:
        f.write(re.sub(r'\n{3,}', '\n\n', '\n'.join(pre)))

    chapters, cur = [], None
    for pno in range(first_body, doc.page_count):
        els = all_pages[pno]
        i, n = 0, len(els)
        while i < n:
            e = els[i]
            if e['kind'] == 'head':
                txt = e['text']
                if ANYNUM_PAT.match(txt) and i + 1 < n and els[i + 1]['kind'] == 'head' \
                        and abs(els[i + 1]['y'] - e['y']) < 14 \
                        and not ANYNUM_PAT.match(els[i + 1]['text']):
                    txt = txt + ' ' + els[i + 1]['text']
                    i += 1
                lvl = heading_level(txt)
                if lvl == 1:
                    cur = [txt, []]
                    chapters.append(cur)
                else:
                    if cur is None:
                        cur = ['正文', []]
                        chapters.append(cur)
                    cur[1].extend(['', '#' * lvl + ' ' + txt, ''])
                i += 1
                continue
            if e['kind'] == 'small':
                j, run = i, []
                while j < n and els[j]['kind'] == 'small':
                    run.append(els[j])
                    j += 1
                md = to_table(run) if len(run) >= 2 else None
                if cur is None:
                    cur = ['正文', []]
                    chapters.append(cur)
                if md:
                    cur[1].extend([''] + md + [''])
                else:
                    ncol = count_cols(run)
                    avg = sum(len(r['text']) for r in run) / max(len(run), 1)
                    if ncol > 10 or (len(run) >= 6 and avg <= 22 and ncol >= 5):
                        # 图形标签区：整块渲染为图片
                        r0 = fitz.Rect(min(r['x'] for r in run) - 6, min(r['y'] for r in run) - 8,
                                       max(r.get('x1', r['x']) for r in run) + 6,
                                       max(r.get('y1', r['y']) for r in run) + 8)
                        rel = f'{img_rel}/p{pno + 1:03d}_fig.png'
                        try:
                            doc[pno].get_pixmap(clip=r0, dpi=110).save(os.path.join(out_dir, rel))
                            cur[1].extend(['', f'![图示]({rel})', ''])
                        except Exception:
                            cur[1].extend(['', f'> （图示区域，见 PDF 原文档第 {pno + 1} 页）', ''])
                    else:
                        for r in run:
                            cur[1].extend(['', '> ' + r['text']])
                i = j
                continue
            if cur is None:
                cur = ['正文', []]
                chapters.append(cur)
            cur[1].extend(['', e['text']])
            i += 1

    for idx, (title, lines) in enumerate(chapters, 1):
        safe = re.sub(r'[\\/:*?"<>|]', '_', title)[:60].strip()
        body = re.sub(r'\n{3,}', '\n\n', '\n'.join(lines))
        with open(os.path.join(out_dir, f'{idx:02d}.{safe}.md'), 'w', encoding='utf-8') as f:
            f.write(f'# {title}\n' + body)
    return len(chapters)


if __name__ == '__main__':
    pdf, out = sys.argv[1], sys.argv[2]
    first = int(sys.argv[3]) if len(sys.argv) > 3 else 14
    print('chapters:', convert(pdf, out, first))
