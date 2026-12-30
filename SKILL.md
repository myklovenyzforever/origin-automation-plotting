---
name: origin-automation-plotting
description: 用 Origin 2024b 和外部 Python 制作、重绘或验收可编辑的科研数据图与多分图，交付 OPJU、矢量图及印刷 TIFF。适用于 Origin 图层、定量图例、区间和方案比较、源表回读，也可分开检查已有 PPTX 工艺管线对接与中文 Word 图表。
---

# Origin 科研绘图

先根据用户的成图用途、已有工程和数据来源选择工作流。优先沿用用户指定的版式和已确认的图号、变量、单位及配色。默认只生成新文件，保留原数据和原工程。

## 定量论文图

1. 先看 [期刊图规范与配方](references/journal.md)，再读 [合成示例](examples/journal_demo.py)。按图中要比较的量选择图型。列清每个面板的源表、列、单位、筛选、计算、绘图顺序和对应图注。没有依据的值保留缺失。
2. 使用 Windows、可用的 Origin 2024b、Times New Roman 和独立的 64 位 Python 3.12。项目根目录下运行，设置 `PYTHONDONTWRITEBYTECODE=1`。依赖见 [journal-requirements.txt](runtime/journal-requirements.txt)。不要接管用户当前的 Origin 窗口。
3. 在独立脚本中使用 `runtime.origin_journal.journal`。本地优先只读打开 `templates/2.6.opju`，其他已批准模板可传 `template=Path(...)`。公开包不含工程或数据，在无模板环境显式传 `blank=True`。若用户指定了模板而文件缺失，先报告缺口。
4. 用 `fig.source()` 保留未变换的输入列，`fig.panel()` 建立方形图层，按序添加可编辑曲线和注释。图例置于框内上方，避让左上角分图号及关键数据。分类轴保留有意义的类别名。新图保持字体、语义配色、单位和线型一致。
5. 每张图使用全新目录。上下文完成后自动只读重开工程，核对源表、绘图坐标、面板和轴，导出并检查图件。核实 `readback.json` 存在，按最终刊印宽度查看 PDF 和 PNG。失败时保留现场，在新目录重试。只通过离线测试时明确说明尚未进行 Origin 实机验收。

公开版首次运行可用以下合成示例。安装依赖只需在独立环境中执行一次。

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -B -X utf8 -m pip install -r runtime/journal-requirements.txt
python -B -X utf8 examples/journal_demo.py output/quad --blank
python -B -X utf8 examples/journal_demo.py output/choice --blank --decisions
```

PDF 导出需要 Windows 上的 Microsoft Edge。缺少该组件时可用 `--no-pdf`，交付时列明缺少 PDF。不要把 PNG 包装成矢量 PDF。公开示例仅用于验证工具，实际研究中使用可追溯的原始输入与独立的绘图脚本。

## 其他工作流

- 复现原报告时保留 [基础样式](runtime/origin_style_kit.py) 的框外上置图例。原有 `origin_linter.py` 的 JSON 检查适用于该报告。期刊图走 `journal_layout.py` 和原生回读。两种模式的 Python 脚本均做静态检查。
- 工艺流程图保持原设备图标、配色与管线语言。新增独立设备图标采用零度正视正投影。使用 [pfd_docking.py](runtime/pfd_docking.py) 检查 PPTX 接口和管线，避免把定量坐标轴规范套到流程图。
- 中文 Word 插图、图题、表格和源文件归档检查使用 [docx_figure_linter.py](runtime/docx_figure_linter.py)。图文摘要单独按委托要求处理。
- 交付前执行 [AGENTS.md](AGENTS.md) 的检查。仅分享经过核准的成果。OPJU、原始表格、模板及日志可能携带隐含数据和本机路径。
