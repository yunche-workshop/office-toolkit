# -*- coding: utf-8 -*-
"""内核测试用的假样例（**不用真实工作文档**）。故意把每个坑都造一遍。
坑位清单见 `DOCUMENT` 上面的注释；改动这里要保证 `DOC_HITS / ALL_HITS` 一起算清楚。"""
import core
import io
import re
import zipfile

W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
NS = ('<w:document %s xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
      'relationships" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
      'xmlns:v="urn:schemas-microsoft:vml" mc:Ignorable="v">' % W_NS)
TERM = "某某银行"
NEW = "某银行股份"

CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                 '<Default Extension="xml" ContentType="application/xml"/>'
                 '<Override PartName="/word/document.xml" ContentType="application/vnd.'
                 'openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                 '</Types>')


def t(text):
    return "<w:t>%s</w:t>" % text


def run(*ts):
    return "<w:r>" + "".join(ts) + "</w:r>"


def para(inner):
    return "<w:p>" + inner + "</w:p>"


# 1 正文 2 跨run 3 转义 4 TAB 硬中断 5 域代码 6 修订删除 7 修订插入
# 8 表格 9 文本框 10 尾随空格 11 自闭合 12 同段两次命中
DOCUMENT = (NS + "<w:body>"
    + para(run(t("本项目由" + TERM + "牵头")))
    + para(run(t("编号")) + '<w:proofErr w:type="spellStart"/>'
           + run(t("某某")) + run(t("银")) + run(t("行"))
           + '<w:proofErr w:type="spellEnd"/>')
    + para(run(t("系统 A&amp;B &lt;核心&gt; 与" + TERM + "对接")))
    + para(run(t("某某")) + "<w:tab/>" + run(t("银行")))
    + para('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
           '<w:r><w:instrText> DOCVARIABLE ' + TERM + ' </w:instrText></w:r>'
           '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    + para('<w:del w:id="1" w:author="a"><w:r><w:delText>' + TERM
           + '</w:delText></w:r></w:del>')
    + para('<w:ins w:id="2" w:author="b">' + run(t("插入的" + TERM)) + "</w:ins>")
    + '<w:tbl><w:tr><w:tc>' + para(run(t("表内：" + TERM))) + "</w:tc></w:tr></w:tbl>"
    + para(run('<w:pict><v:shape><v:textbox><w:txbxContent>'
               + para(run(t("文本框里的" + TERM)))
               + "</w:txbxContent></v:textbox></v:shape></w:pict>"))
    + para(run('<w:t xml:space="preserve">' + TERM + ' </w:t>'))
    + para(run("<w:t/>"))
    + para(run(t(TERM + " 与" + TERM + " 同行")))
    + "</w:body></w:document>")

# 页眉/页脚/脚注的根元素各是其自己（Word 就是这么写的），不能套在 w:document 里
HDR_ROOT = '<w:hdr %s xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"/>'
HEADER = ('<w:hdr %s xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
          % W_NS) + para(run(t("第 1 页 · " + TERM + " 信息中心"))) + "</w:hdr>"
FOOTNOTES = ('<w:footnotes %s><w:footnote w:id="1">' % W_NS
             + para(run(t("脚注：" + TERM))) + "</w:footnote></w:footnotes>")
STYLES = ('<w:styles %s><w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/>'
          "<w:rPr><w:b/></w:rPr></w:style></w:styles>" % W_NS)
CORE = ('<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
        'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:creator>" + TERM + " 运维处</dc:creator></cp:coreProperties>")
APP = ('<Properties xmlns="urn:schemas-microsoft-com:office:office"><Company>'
       + TERM + "</Company></Properties>")

DOC_HITS = 9                              # document.xml 部件内命中（不含 TAB 那个假命中）
ALL_HITS = DOC_HITS + 4                   # + 页眉 脚注 core app


def make_docx(path, document=DOCUMENT):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in (("[Content_Types].xml", CONTENT_TYPES),
                           ("word/document.xml", document),
                           ("word/header1.xml", HEADER),
                           ("word/footnotes.xml", FOOTNOTES),
                           ("word/styles.xml", STYLES),
                           ("docProps/core.xml", CORE),
                           ("docProps/app.xml", APP),
                           ("word/_rels/document.xml.rels",
                            '<Relationships xmlns="http://schemas.openxmlformats.org/'
                            'package/2006/relationships"/>')):
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            z.writestr(zi, data.encode("utf-8"))
    with open(path, "wb") as f:
        f.write(buf.getvalue())


def part(path, name):
    with zipfile.ZipFile(path) as z:
        return z.read(name).decode("utf-8")


def naive_join(xml_text):
    """朴素拼接：所有 <w:t> 首尾相接（**会造出 TAB 那种假命中，只用于对照**）。"""
    return "".join(x["text"] for x in core.tokenize(xml_text.encode("utf-8")))


def group_join(xml_text):
    """按内核的"连续段"拼接后再连接：段与段之间插 |，所以 TAB 两侧不会被拼成词。"""
    import xml.etree.ElementTree as ET
    groups, _ = core.collect_groups(ET.fromstring(xml_text.encode("utf-8")))
    return "|".join("".join(x for _, x in g) for g in groups)


def runs_of(x):
    return len(re.findall(r"<w:r[ >/]", x))
