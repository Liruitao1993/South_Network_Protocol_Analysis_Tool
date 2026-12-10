# DLMS/COSEM 协议资料（协议序号 2）

> 对应 GUI 协议下拉框：**索引 2「HDLC/国网DLMS」、索引 3「DLMS-APDU(国网)」、索引 4「DLMS Wrapper 裸报文」、索引 5「DLMS-APDU 裸报文」**。
> 相关解析代码：`hdlc_parser.py`（链路层）、`dlms_parser.py`（APDU 基础）、`dlms_deep_parser.py`（xDLMS 深度解析）。
> 资料整理时间：2026-10-23。

---

## 一、版本现状（先说清楚哪些是"最新"、哪些是"能拿到的"）

| 文档 | 当前最新版 | 本项目已收录 | 说明 |
| --- | --- | --- | --- |
| Green Book（1000-2，架构与协议） | **Ed.12**，2025-05-28 | **Ed.11 V1.0**，2021-12-21，615 页全文 | 公开渠道可获得的最高**完整**版本。Ed.12 相对 Ed.11 的增量集中在 LPWAN/CoAP 传输、新增通信 profile 与部分 profile 勘误；**xDLMS 服务、A-XDR 编码、HDLC 链路、安全机制主体未变** |
| Blue Book（1000-1，接口类+OBIS） | **Ed.18**，2026-02-27（Part 1 OBIS / Part 2 接口类） | 仅 **Ed.7（2005）官方摘录** | 接口类定义与 OBIS 编码体系可参考，但缺 Ed.15+ 新增/改版类（Security setup 版本演进、Payment、G3/PRIME 相关等）。**建议后续按需补齐** |
| White Book（1002，术语表） | Ed.2，2026-04-20 | Ed.1（2003） | 术语查询够用 |
| Yellow Book（1001-1，一致性测试） | 持续更新 | Ed.2（2002）摘录 | 只用于了解认证流程 |
| IEC 62056-46（HDLC 数据链路层） | Ed.1.1，2007-02 | **全文**（76 页） | 与 Green Book 第 8 章一致，是 HDLC 解析的权威依据 |
| IEC 62056-6-2（COSEM 接口类） | 2023 版（EN IEC 62056-6-2:2023） | 官方 **14 页预览** | 仅封面+目录片段，用于确认版本与章节编号 |

**为什么没有 Blue Book Ed.18 / Green Book Ed.12 全文**：DLMS UA 对彩色书收费（Green Book Ed.12 €1,500；Blue Book Ed.18 同价），仅会员可在 myDLMS 下载，非会员只能申请免费**摘录**（https://www.dlms.com/excerpts-download-form/ ，需填表+人机验证）。

---

## 二、文件清单

```
2.DLMS协议/
├── README.md                                  ← 本文件
├── 01.核心规范（DLMS UA 彩色书）/
│   ├── DLMS-UA-1000-2-Green-Book-Ed11-V1.0-2021-12-21.pdf     ← 主参考，615 页
│   ├── Green-Book-Ed11-markdown/                              ← 上述 PDF 的 Markdown（21 个文件 + images/）
│   ├── Excerpt-Blue-Book-Ed7-2005-摘录.pdf / .md               ← COSEM 接口类与 OBIS（旧版）
│   ├── Excerpt-Green-Book-Ed5-2005-摘录.pdf / .md
│   ├── Excerpt-Yellow-Book-Ed2-2002-摘录.pdf / .md
│   └── White-Book-Ed1-2003-COSEM术语表.pdf / .md
├── 02.IEC 62056国际标准/
│   ├── IEC-62056-46-2007-HDLC数据链路层.pdf                    ← 全文
│   └── IEC-62056-6-2-2023-COSEM接口类-官方预览.pdf
└── 03.参考与培训资料/
    ├── DLMS协议培训-2022-中文.pdf                               ← 24 页，入门/报文实例
    ├── 计量术语表-Metering-Glossary.pdf / .md
    └── pdf2md转换脚本/                                        ← 本目录 Markdown 的生成脚本，后续新文档可复用
```

Green Book 的 Markdown 按**一级章节**拆分，文件名前缀即章号：

| 文件 | 内容 |
| --- | --- |
| `00.封面与目录.md` | 封面、全套目录（可全文检索章节号） |
| `01.正文.md` | Foreword、Ed.9/10/11 主要技术变更清单 |
| `02.1 Scope.md` | 第 1 章 范围 |
| `03.2 Normative references.md` | 第 2 章 引用标准（含 Blue Book Ed.15 的引用方式） |
| `04.3 Terms...md` | 第 3 章 术语与缩略语（约 40 页，查缩写用） |
| `05.4 Information exchange in DLMS_COSEM.md` | 第 4 章 信息交换模型 |
| `06.5 Physical layer...md` | 第 5 章 面向连接物理层（含 Mode E 切换） |
| `07.6 Direct Local Connection.md` | 第 6 章 本地直连（IEC 62056-21） |
| `08.7 DLMS_COSEM transport layer for IP networks.md` | 第 7 章 Wrapper / CoAP 传输层 |
| `09.8 Data Link Layer using the HDLC protocol.md` | **第 8 章 HDLC 链路层**（帧格式、地址、控制域、分段、FCS） |
| `10.9 DLMS_COSEM application layer.md` | **第 9 章 应用层**（ACSE、xDLMS 服务、A-XDR、安全、GBT、ACCESS） |
| `11.10 Using the DLMS_COSEM application layer in various...md` | 第 10 章 各 profile 下的应用层用法 |
| `12.11 AARQ and AARE encoding examples.md` | 第 11 章 关联报文编码实例 |
| `13.12 Encoding examples_ AARQ and AARE APDUs using a ciphered...md` | 第 12 章 加密报文实例 |
| `14.13 S-FSK PLC encoding examples.md` | 第 13 章 S-FSK 实例 |
| `15.14 Data transfer service examples.md` | **第 14 章 GET/SET/ACCESS/Profile 编码实例（最实用）** |
| `16.15 Data transfer service examples over LPWAN...md` | 第 15 章 LPWAN 实例 |
| `17.Annex A.md` ~ `20.Annex D.md` | 附录 A-D（规范性/资料性） |

---

## 三、Markdown 转换说明与已知限制

- 转换脚本：`03.参考与培训资料/pdf2md转换脚本/pdf2md9.py`（正文单篇）与 `pdf2md_single.py`（摘录类小文档），基于 PyMuPDF 自行实现，不依赖第三方转换库。
- 识别规则：正文 10pt / 表格 8pt / 标题 11pt 或加粗+编号；页眉页脚按 y 坐标剔除；编号（如 `9.4.6.13`）单独成行时与标题行合并。
- 图片：PDF 内嵌位图按 bbox 渲染为 PNG（`images/`），图形由多个小位图拼装时按文本块区域整体截图，因此图内文字不可检索，需看图。
- 表格：按列 x0 聚簇还原成 Markdown 表。**已知限制**：① 跨页表格会断成两段；② 合并单元格用空列体现，纵向合并会拆成多行；③ 极少数复杂表会错行。
- **凡涉及报文字节级细节，一律以同目录 PDF 原文为准**，Markdown 用于检索、定位与快速阅读。

---

## 四、按"要解析什么"定位章节（开发用）

| 解析需求 | Green Book 章节 | 对应 MD 文件 | 现有代码 |
| --- | --- | --- | --- |
| HDLC 帧格式 Type 3（0x7E 起止、地址域、控制域、HCS/FCS） | 8.4.2 ~ 8.4.4 | `09.8 ...md` | `hdlc_parser.py` |
| 帧类型（SNRM / UA / DISC / DM / UI / I / RR / RNR） | 8.4.3 | `09.8 ...md` | `hdlc_parser.py` |
| 分段与重组（I-FIRST / I-FRAGMENT / I-LAST） | 8.4.5.4.4、8.4.5.4.5 | `09.8 ...md` | 部分 |
| LLC 子层（E6 E6 00 / E6 E7 00） | 8.3 | `09.8 ...md` | 部分 |
| 地址域编码（1/2/4 字节，扩展地址） | 8.4.2 | `09.8 ...md` | 部分 |
| AARQ / AARE（BER 编码的 ACSE APDU） | 9.3、第 11 章 | `10.9 ...md`、`12.11 ...md` | `dlms_parser.py`（基础） |
| xDLMS GET / SET / ACTION（含 with-list、block） | 9.4.2 ~ 9.4.6 | `10.9 ...md` | `dlms_deep_parser.py` |
| 通用块传输 GBT | 9.4.6.13 | `10.9 ...md` | 待完善 |
| ACCESS 服务（多对象批量访问） | 9.4.7 | `10.9 ...md` | 待完善 |
| DataNotification / EventNotification | 9.4.8、9.4.9 | `10.9 ...md` | 待完善 |
| A-XDR 数据类型与编码规则 | 9.4.4（引 IEC 61334-6） | `10.9 ...md` | `dlms_deep_parser.py` |
| LN / SN 引用与 SN_Mapper | 9.1.5、9.4.1 | `10.9 ...md` | 未支持 |
| 安全：LLS / HLS 机制 1-10、Glo-/Ded-ciphering、安全套件 0/1/2 | 9.5 及 Annex | `10.9 ...md`、`17~20.Annex` | 未支持 |
| Wrapper（TCP-UDP/IP，含版本号/长度域） | 7.2 | `08.7 ...md` | `dlms_parser.py`（识别） |
| CoAP 传输 | 7.4 | `08.7 ...md` | 未支持 |
| 报文实例（GET/SET/ACCESS/BT/Profile buffer） | 第 14 章 | `15.14 ...md` | 参照用 |
| COSEM 接口类属性表 / OBIS 编码 | Blue Book（见 01 目录摘录） | `Excerpt-Blue-Book-Ed7...md` | 按需硬编码 |

---

## 五、后续补齐建议（按性价比排序）

1. **Blue Book Ed.18 的接口类属性表**——解析 `Profile generic`、`Register table`、`Security setup` 时必须。途径：DLMS UA 购买（约 €1,500）或申请官方免费摘录；也可先对照 IEC 62056-6-2 的对应章节编号。
2. **IEC 62056-6-1:2023（OBIS）**——若要做 OBIS 中文名称映射，需要完整代码表。
3. **IEC 62056-21**——Mode A-E 本地直读握手（项目 `06.5`/`07.6` 章有流程描述，但字节级细节在该标准）。
4. Green Book Ed.12——若后续要支持 LPWAN/CoAP 新 profile 再补，纯 HDLC + Wrapper 场景 Ed.11 已足够。

---

## 六、来源与许可

- Green Book Ed.11 V1.0 PDF：`https://github.com/zhuyangfei/DLMS-green-book`（公开仓库副本）。
- 蓝/绿/黄/白皮书旧版摘录：荷兰 Radboud University 课程公开资料（`cs.ru.nl/~marko/onderwijs/bss/SmartMeter/`）。
- IEC 62056-46：项目原有文件，本次归入本目录。
- 所有文档版权归 DLMS User Association / IEC 所有，**仅限内部技术研究与产品开发参考**，不得对外分发或用于商业再发布。
