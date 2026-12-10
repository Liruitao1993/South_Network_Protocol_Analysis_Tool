# -*- coding: utf-8 -*-
"""小体量规范摘录 PDF -> 单个 Markdown 文件（复用 pdf2md9 的解析函数）"""
import os
import re
import sys
import fitz
import pdf2md9 as M


def convert_single(pdf_path, out_md, img_rel='images'):
    out_dir = os.path.dirname(os.path.abspath(out_md))
    doc = fitz.open(pdf_path)
    lines = []
    for pno in range(doc.page_count):
        els = M.page_elements(doc[pno], pno, img_rel, out_dir)
        i, n = 0, len(els)
        while i < n:
            e = els[i]
            if e['kind'] == 'head':
                txt = e['text']
                if M.ANYNUM_PAT.match(txt) and i + 1 < n and els[i + 1]['kind'] == 'head' \
                        and abs(els[i + 1]['y'] - e['y']) < 14 \
                        and not M.ANYNUM_PAT.match(els[i + 1]['text']):
                    txt = txt + ' ' + els[i + 1]['text']
                    i += 1
                lines.extend(['', '#' * M.heading_level(txt) + ' ' + txt, ''])
                i += 1
                continue
            if e['kind'] == 'small':
                j, run = i, []
                while j < n and els[j]['kind'] == 'small':
                    run.append(els[j])
                    j += 1
                md = M.to_table(run) if len(run) >= 2 else None
                if md:
                    lines.extend([''] + md + [''])
                else:
                    for r in run:
                        lines.extend(['', '> ' + r['text']])
                i = j
                continue
            lines.extend(['', e['text']])
            i += 1
    body = re.sub(r'\n{3,}', '\n\n', '\n'.join(lines))
    with open(out_md, 'w', encoding='utf-8') as f:
        f.write(body)
    return len(body)


if __name__ == '__main__':
    print(convert_single(sys.argv[1], sys.argv[2]))
