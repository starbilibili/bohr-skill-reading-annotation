# 从卡片回到原文

用卡片 annotation_id 找到批注，核对 source、sha256、anchor、quote、comment 和原始颜色。用 manifest.csv 定位规范副本或原始路径。文本摘录保留原语种。引用时把读者意见和正文分开。

## PDF

1. 页号从 1 开始，按页面树 Kids 顺序。先对照页上印刷页码，两者可能有封面偏差。rect、quad_points、ink_list 使用 PDF 用户空间坐标。rect 归一为最小和最大坐标，后两项保留点序。标准页面通常以左下为原点。查看器若使用左上原点，需按裁切框、缩放与旋转另做变换。
2. 每八个 QuadPoints 数值界定一个四边形，脚本取外接框与文字基线附近的估计字符区间求交。无四边形才尝试 Rect。逐字检查首尾、空格、断词、相邻行及另一栏。文字宽度只是估算，medium 仍要复核。文本注释的 Contents 只作 comment。
3. 左右两侧各有至少两段且垂直分布交叠时启用双栏启发式，按左栏再右栏读取。查看 two_column_pages。跨栏标题、脚注、表格、旋转字、表单 XObject、复杂字体与增量修订可能导致漏读、串栏或错页。不要自动据此迁移坐标。
4. 识别常用对象流、ASCII85、ASCIIHex、Flate、基础文本操作与简单 ToUnicode 映射。检查末 2048 字节的 %%EOF 和加密标记。该检查不能证明文件完整。Info 字段优先，XMP 保留独立映射。前两页只扫描参考文献标题之前的 DOI 和 arXiv 候选；标题识别兼容 Markdown 井号、多级序号与双语写法（如 `## 1.2 References`、`(5) 参考文献`、Works Cited、引用文献），正文中引用别文的号码仍需核对。创建日期不能充当出版年。
5. 核对 metadata、backend、empty_pages 与 issues。PyMuPDF 可按已知标记区域补读空白或含替换字符的引文，见 quote_backend。无正文、评论及笔迹的 Link、Popup、Widget 计入 skipped_non_reading_annots。无文本层、无法解码的文本层、空白页都可能进入同一待查队列。

## 扫描、手写与外部转写

本包不执行 OCR 或笔迹识别。保留图像、Ink 笔划、页号、颜色和可得矩形。若已有转写数据，按 JSON 记录提供 quote、page、bbox、source、ocr_confidence（0 至 1）及可选 tags。低于 0.9 标记 below_threshold，达到阈值仍标记 check_geometry。转写以该记录为证据，目标路径仅为线索。

有权进行人工校正时，在原页选取至少三个分散的文字基准点，按已知缩放、平移和旋转将转写框映射回原页。另用独立基准点检查误差。若边界越过相邻行、出现多处同文或缺少原图，保留低置信度。记录前后坐标、变换、页码基准、校正人、时间和依据，随契约附加交付。禁止伪造坐标或把估计几何升格为正文真值。

## 其他格式

- DOCX 只读标准 ZIP 中正文、评论与核心属性。按第 1 段起、段内偏移从 0 起。无分页引擎，不推断物理页。页眉、复杂修订及嵌套文本框需人工复核。
- HTML 读静态标签与常用 meta，行从 1、列从 0 起。动态脚本、CSS 生成文字与远端页面均不执行。Markdown 的高亮、引文、注释和页码按单行识别，跨行标记、代码块和复杂转义需复查。
- 轻量 BibTeX 支持引号、嵌套大括号和简单裸值。RIS 按 ER 分隔。TeX 只识别常用标记，不展开宏。Markdown 表格按竖线分列。YAML 支持缩进映射、序列、基础标量和 JSON 风格行内值，不展开别名或多行块。XML 按本地标签取值。行号、段号和记录号从 1 起。
- config/annotation_schema.yaml 的 color_meanings 默认为空。只在有图例时将实际颜色字符串（如 yellow 或数组的字符串表示）映射至语义，并保留图例位置。未配置的值保持 null。

单文件限流复查：`python3 -B "$S/scripts/scan_and_extract.py" --work "$W" --summary --entry <相对路径> --max-chars 3500`（先按 SKILL.md 自举 S/W）。缺材料或扫描异常时的降级证据见 $W/partial_diagnostics.json 与 $O/final_reply_brief.md。
