# Origin 自动化科研绘图

用外部 Python 驱动 Origin 2024b，生成可编辑的多面板科研图。每张图的原始输入、绘图坐标和图层都保存在 OPJU 中。程序会重新打开工程核对数据，并导出 SVG、矢量 PDF、600 dpi PNG 和 LZW TIFF。

[技能入口](../SKILL.md) · [排版与核验规范](../references/journal.md) · [示例源码](../examples/journal_demo.py)

## 快速试画

需要 Windows、已激活的 Origin 2024b、Times New Roman 和 64 位 Python 3.12。以下 PowerShell 命令在仓库根目录及独立 Python 环境中执行。两幅示例均使用合成数据，无需自备模板。

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -B -X utf8 -m pip install -r runtime/journal-requirements.txt
python -B -X utf8 examples/journal_demo.py output/quad --blank
python -B -X utf8 examples/journal_demo.py output/choice --blank --decisions
```

每次使用新输出目录。默认通过本机 Microsoft Edge 生成 PDF，无 Edge 时添加 `--no-pdf`。成功后检查输出目录里的 `readback.json`，并按成品大小复核图文位置。公开版不分发 Origin 软件、用户工程或实验数据。

## 合成数据示例

**模型与观测、成对比较、包络与阈值、分项与净值**

![Four native Origin panels with paired points, bands and signed bars](../references/gallery.png)

**最优方案区间与双目标支配关系**

![Decision intervals and a two-objective Pareto plot](../references/decisions.png)

## 验证

静态检查与单元测试可在未启动 Origin 时运行。工程重开、导出和版面验收需要在安装了 Origin 的环境中另行执行。

```powershell
python -B -X utf8 runtime/origin_linter.py runtime examples
python -B -X utf8 -m unittest discover -s tests
```
