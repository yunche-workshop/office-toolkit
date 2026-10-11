# -*- coding: utf-8 -*-
"""纯标准库写 .docx / .xlsx（Office Open XML 包）。

为什么自己写而不引 python-docx / openpyxl：
这个工具的全部卖点是"文件不出本机 + 免安装单 exe + 零第三方依赖"，
引库就要跟它的版本和 bug，而且 PyInstaller 产物里多两坨我们兜不住的代码。
DOCX 和 XLSX 本质就是 zip + XML，和 img2pdf 自己写 PDF 字节流是同一条路。

⚠️ 这里刻意**只做排版，不做内容**：调用方给什么文字就写什么文字，
一个字的"帮你生成"都没有。周报是给领导签字的东西，工具替你编内容就是造假。
"""
import zipfile
from xml.etree import ElementTree as ET

W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
DOC_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"

# OOXML 里字号单位是"半磅"：24 = 12pt（小四），28 = 14pt（四号），32 = 16pt（三号）
FONT_TITLE = "黑体"
FONT_BODY = "宋体"
SZ_TITLE = "32"
SZ_HEAD = "28"
SZ_BODY = "24"


def esc(s):
    """XML 文本转义。& 必须先换，否则 <、> 会被二次转义成 &lt;amp;。"""
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def col_name(i):
    """1 起算：1->A, 26->Z, 27->AA。写错这一条，Excel 会静默错位，所以单独测。"""
    s = ""
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def write_package(path, entries):
    """固定时间戳、固定顺序 —— 同一份内容两次打包必须出同样的字节。

    这不是洁癖：可复现 = 别人拿到 exe 自己打包也能核对，也方便测试断言。
    """
    stamp = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            payload = data.encode("utf-8") if isinstance(data, str) else data
            z.writestr(info, payload)


def read_package(path):
    """stdlib 回读，给单测用：不依赖任何第三方就能证明包结构是合法的。"""
    out = {}
    with zipfile.ZipFile(path) as z:
        bad = z.testzip()
        if bad is not None:
            raise ValueError("包内条目 CRC 坏了：%s" % bad)
        for name in z.namelist():
            out[name] = z.read(name).decode("utf-8")
    return out


# ================================ DOCX ================================

DOCX_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:styles ' + W_NS + '>'
    '<w:docDefaults><w:rPrDefault><w:rPr>'
    '<w:rFonts w:ascii="Times New Roman" w:eastAsia="' + FONT_BODY +
    '" w:hAnsi="Times New Roman"/>'
    '<w:sz w:val="' + SZ_BODY + '"/><w:szCs w:val="' + SZ_BODY + '"/>'
    '</w:rPr></w:rPrDefault>'
    '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="360" w:lineRule="auto"/>'
    '</w:pPr></w:pPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
    '<w:name w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="DocTitle">'
    '<w:name w:val="Doc Title"/><w:basedOn w:val="Normal"/>'
    '<w:pPr><w:jc w:val="center"/><w:spacing w:after="240"/></w:pPr>'
    '<w:rPr><w:rFonts w:eastAsia="' + FONT_TITLE + '"/><w:b/>'
    '<w:sz w:val="' + SZ_TITLE + '"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="SecHead">'
    '<w:name w:val="Section Head"/><w:basedOn w:val="Normal"/>'
    '<w:pPr><w:spacing w:before="200" w:after="100"/><w:outlineLvl w:val="1"/></w:pPr>'
    '<w:rPr><w:rFonts w:eastAsia="' + FONT_TITLE + '"/><w:b/>'
    '<w:sz w:val="' + SZ_HEAD + '"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Meta">'
    '<w:name w:val="Meta"/><w:basedOn w:val="Normal"/>'
    '<w:pPr><w:jc w:val="left"/></w:pPr>'
    '<w:rPr><w:color w:val="595959"/><w:sz w:val="21"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Body">'
    '<w:name w:val="Body"/><w:basedOn w:val="Normal"/>'
    '<w:pPr><w:ind w:firstLineChars="200" w:firstLine="480"/></w:pPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="ListItem">'
    '<w:name w:val="List Item"/><w:basedOn w:val="Normal"/>'
    '<w:pPr><w:ind w:left="480" w:hanging="480"/></w:pPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Empty">'
    '<w:name w:val="Empty"/><w:basedOn w:val="Normal"/>'
    '<w:pPr><w:ind w:left="480"/></w:pPr>'
    '<w:rPr><w:color w:val="808080"/><w:i/></w:rPr></w:style>'
    "</w:styles>")

DOCX_STYLE_OF = {"title": "DocTitle", "h": "SecHead", "kv": "Meta",
                 "p": "Body", "li": "ListItem", "none": "Empty"}


def docx_document_xml(blocks):
    body = []
    for kind, text in blocks:
        if kind not in DOCX_STYLE_OF:
            raise ValueError("未知的段落类型：%r（只认 %s）"
                             % (kind, "/".join(sorted(DOCX_STYLE_OF))))
        style = DOCX_STYLE_OF[kind]
        body.append('<w:p><w:pPr><w:pStyle w:val="%s"/></w:pPr>'
                    '<w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>'
                    % (style, esc(text)))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            "<w:document " + W_NS + "><w:body>" + "".join(body) +
            '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800" '
            'w:header="851" w:footer="992"/></w:sectPr></w:body></w:document>')


def _core_xml(title, author):
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            "<dc:title>" + esc(title) + "</dc:title>"
            "<dc:creator>" + esc(author) + "</dc:creator>"
            "<cp:lastModifiedBy>" + esc(author) + "</cp:lastModifiedBy>"
            "</cp:coreProperties>")


def build_docx(path, blocks, title="周报", author=""):
    """blocks: [(kind, text)]，kind 见 DOCX_STYLE_OF。"""
    if not blocks:
        raise ValueError("内容是空的，不写文件（空 docx 会让人以为没生成成功）")
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="' + CT_NS + '">'
          '<Default Extension="rels" ContentType='
          '"application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType='
          '"application/vnd.openxmlformats-officedocument.'
          'wordprocessingml.document.main+xml"/>'
          '<Override PartName="/word/styles.xml" ContentType='
          '"application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
          '<Override PartName="/docProps/core.xml" ContentType='
          '"application/vnd.openxmlformats-package.core-properties+xml"/>'
          '<Override PartName="/docProps/app.xml" ContentType='
          '"application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
          "</Types>")
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/'
            'relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/extended-properties" Target="docProps/app.xml"/>'
            "</Relationships>")
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                'relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                '2006/relationships/styles" Target="styles.xml"/></Relationships>')
    app = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           "<Properties xmlns=\"http://schemas.openxmlformats.org/officeDocument/2006/"
           'extended-properties"><Application>WeeklyLedger</Application>'
           "<Company>yunche-workshop</Company></Properties>")
    write_package(path, [("[Content_Types].xml", ct), ("_rels/.rels", rels),
                         ("word/document.xml", docx_document_xml(blocks)),
                         ("word/_rels/document.xml.rels", doc_rels),
                         ("word/styles.xml", DOCX_STYLES),
                         ("docProps/core.xml", _core_xml(title, author)),
                         ("docProps/app.xml", app)])
    return path


def docx_paragraphs(path):
    """stdlib 读回段落 [(样式名, 文本)]，给单测和"导出后自查"用。"""
    out = []
    for name, xml in read_package(path).items():
        if not name.endswith("word/document.xml"):
            continue
        root = ET.fromstring(xml)
        for p in root.iter("{%s}p" % DOC_NS):
            style = ""
            texts = []
            for node in p.iter():
                tag = node.tag.split("}")[-1]
                if tag == "pStyle":
                    style = node.get("{%s}val" % DOC_NS, "")
                elif tag == "t":
                    texts.append(node.text or "")
            out.append((style, "".join(texts)))
    return out


# ================================ XLSX ================================

XLSX_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="' + SHEET_NS + '">'
    '<fonts count="2">'
    '<font><sz val="11"/><color theme="1"/><name val="' + FONT_BODY +
    '"/><charset val="134"/></font>'
    '<font><b/><sz val="11"/><color theme="1"/><name val="' + FONT_TITLE +
    '"/><charset val="134"/></font>'
    "</fonts>"
    '<fills count="3">'
    "<fill><patternFill patternType=\"none\"/></fill>"
    "<fill><patternFill patternType=\"gray125\"/></fill>"
    '<fill><patternFill patternType="solid"><fgColor rgb="FFEAEFF7"/>'
    '<bgColor indexed="64"/></patternFill></fill>'
    "</fills>"
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="3">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
    '<alignment vertical="top" wrapText="1"/></xf>'
    '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" '
    'applyFill="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/>'
    "</xf>"
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
    '<alignment vertical="top"/></xf>'
    "</cellXfs>"
    '<cellStyles count="1"><cellStyle name="常规" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>")


def sheet_xml(header, rows, widths, freeze=True):
    cols = "".join('<col min="%d" max="%d" width="%s" customWidth="1"/>'
                   % (i + 1, i + 1, widths[i]) for i in range(len(header)))
    head_cells = "".join('<c r="%s1" s="1" t="inlineStr"><is><t>%s</t></is></c>'
                         % (col_name(i + 1), esc(v)) for i, v in enumerate(header))
    out = ['<row r="1" ht="22" customHeight="1">%s</row>' % head_cells]
    for n, row in enumerate(rows, start=2):
        cs = []
        for i, v in enumerate(row):
            if v is None or v == "":
                continue
            if i >= len(header):
                raise ValueError("第 %d 行有 %d 列，超过表头的 %d 列"
                                 % (n - 1, i + 1, len(header)))
            cs.append('<c r="%s%d" s="%d" t="inlineStr">'
                      '<is><t xml:space="preserve">%s</t></is></c>'
                      % (col_name(i + 1), n, 0, esc(v)))
        out.append('<row r="%d">%s</row>' % (n, "".join(cs)))
    view = ('<sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
            'activePane="bottomLeft" state="frozen"/></sheetView>' if freeze
            else '<sheetView workbookViewId="0"/>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="' + SHEET_NS + '">'
            '<dimension ref="A1:%s%d"/>' % (col_name(len(header)), len(rows) + 1) +
            "<sheetViews>" + view + "</sheetViews>"
            '<sheetFormatPr defaultRowHeight="16"/>'
            "<cols>" + cols + "</cols>"
            "<sheetData>" + "".join(out) + "</sheetData>"
            '<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" '
            'footer="0.3"/></worksheet>')


def build_xlsx(path, sheets):
    """sheets: [(表名, 表头, 行, 列宽)]。表名会直接出现在 Excel 底部标签上。"""
    if not sheets:
        raise ValueError("没有工作表，不写文件")
    names = [s[0] for s in sheets]
    if len(set(names)) != len(names):
        raise ValueError("表名重复：Excel 不允许，会打开就报错（%s）" % names)
    for s in sheets:
        if len(s[1]) != len(s[3]):
            raise ValueError("表「%s」表头 %d 列但列宽给了 %d 个"
                             % (s[0], len(s[1]), len(s[3])))
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="' + CT_NS + '">'
          '<Default Extension="rels" ContentType='
          '"application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/workbook.xml" ContentType='
          '"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
          '<Override PartName="/xl/styles.xml" ContentType='
          '"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
          + "".join('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType='
                    '"application/vnd.openxmlformats-officedocument.spreadsheetml.'
                    'worksheet+xml"/>' % (i + 1) for i in range(len(sheets))) +
          '<Override PartName="/docProps/core.xml" ContentType='
          '"application/vnd.openxmlformats-package.core-properties+xml"/>'
          "</Types>")
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/'
            'relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            "</Relationships>")
    wb = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
          "<workbookPr/><sheets>"
          + "".join('<sheet name="%s" sheetId="%d" r:id="rId%d"/>'
                    % (esc(s[0]), i + 1, i + 1) for i, s in enumerate(sheets)) +
          "</sheets><calcPr calcId=\"0\"/></workbook>")
    wb_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
               'relationships">'
               + "".join('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/'
                         'officeDocument/2006/relationships/worksheet" Target='
                         '"worksheets/sheet%d.xml"/>' % (i + 1, i + 1)
                         for i in range(len(sheets))) +
               '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/'
               '2006/relationships/styles" Target="styles.xml"/>' % (len(sheets) + 1) +
               "</Relationships>")
    entries = [("[Content_Types].xml", ct), ("_rels/.rels", rels),
               ("xl/workbook.xml", wb), ("xl/_rels/workbook.xml.rels", wb_rels),
               ("xl/styles.xml", XLSX_STYLES)]
    for i, s in enumerate(sheets):
        entries.append(("xl/worksheets/sheet%d.xml" % (i + 1),
                        sheet_xml(s[1], s[2], s[3])))
    entries.append(("docProps/core.xml", _core_xml("周报表", "")))
    write_package(path, entries)
    return path


def sheet_cells(path, sheet_index=1):
    """stdlib 读回某个表，返回 [[值]]，第一行是表头。给单测用。"""
    pkg = read_package(path)
    root = ET.fromstring(pkg["xl/worksheets/sheet%d.xml" % sheet_index])
    rows = []
    for row in root.iter("{%s}row" % SHEET_NS):
        vals = []
        for c in row.findall("{%s}c" % SHEET_NS):
            t = c.find("{%s}is/{%s}t" % (SHEET_NS, SHEET_NS))
            vals.append(t.text if t is not None and t.text is not None else "")
        rows.append(vals)
    return rows
