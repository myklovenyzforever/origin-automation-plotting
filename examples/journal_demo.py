"""Synthetic measurements and scenarios only. Never reads an external dataset."""
import argparse
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime.origin_journal import Axis, GRAY, journal
from runtime.journal_decisions import pareto_mask, winner_segments


def draw(fig):
    orange = fig.palette.assign("Method 1", "orange_brown")
    green = fig.palette.assign("Method 2", "green_darkgreen")
    blue = fig.palette.assign("Method 3", "blue_darkblue")

    time = list(range(101))
    response = [.06 + .94 / (1 + math.exp((52-i)/7.5)) for i in time]
    samples = [8, 17, 26, 35, 44, 53, 62, 71, 80, 89, 98]
    measured = [response[i] + .025*math.sin(i/6) for i in samples]
    fig.source("Synthetic readings", Time=samples, Response=measured)
    fig.source("Synthetic model", Time=time, Prediction=response)
    a = fig.panel(Axis(0, 100, 20, "Time (s)"), Axis(0, 1.4, .2, "Relative response"))
    line = a.plot("Model", time, response, color=orange.line_hex)
    dots = a.plot("Samples", samples, measured, kind="points", color=orange.symbol_hex, symbol=1)
    a.legend([(line, "Model"), (dots, "Samples")], columns=2)

    labels = ["Set I", "Set II", "Set III", "Set IV"]
    left, right = [14, 26, 19, 28], [32, 41, 48, 36]
    fig.source("Synthetic pairs", Group=labels, Initial=left, Final=right)
    categories = Axis(.4, 5.6, 1, labels=list(enumerate(labels, 1)))
    b = fig.panel(Axis(0, 60, 10, "Efficiency (%)"), categories)
    y = list(range(1, 5))
    for i, first, last in zip(y, left, right):
        b.plot(f"Pair {i}", [first, last], [i, i], color=blue.line_hex, width=1.1)
    initial = b.plot("Initial", left, y, color=blue.symbol_hex, kind="points", hollow=True, size=5.4)
    final = b.plot("Final", right, y, color=blue.symbol_hex, kind="points", size=5.4)
    b.legend([(initial, "Initial"), (final, "Final")], columns=2)

    load = [i/20 for i in range(21)]
    lower = [0.05+.32*x**2 for x in load]
    upper = [v+.19 for v in lower]
    fig.source("Synthetic envelope", Load=load, Lower=lower, Upper=upper)
    c = fig.panel(Axis(0, 1, .2, "Load fraction"), Axis(0, .8, .2, "Specific work (kWh/kg)"))
    c.band("Envelope", load, lower, upper, green.line_hex)
    limit = c.plot("Limit", [0, 1], [.45, .45], color=green.symbol_hex, dash=5, width=1.1)
    c.legend([(green.line_hex, "Range"), (limit, "Limit")], columns=2)

    debit = [-19, -31, -25, -14]
    credit = [31, 24, 37, 28]
    fig.source("Synthetic balance", Group=labels, Debit=debit, Credit=credit)
    d = fig.panel(Axis(-40, 40, 20, "Balance (MW)"), categories)
    for i, neg, pos in zip(y, debit, credit):
        d.bar(f"Debit {i}", i, neg, 0, orange.line_hex)
        d.bar(f"Credit {i}", i, 0, pos, blue.line_hex)
    d.plot("Zero", [0, 0], [.4, 4.6], color=GRAY, width=.7)
    net = d.plot("Net", [v+w for v,w in zip(debit,credit)], y, kind="points", symbol=5)
    d.legend([(orange.line_hex, "Debit"), (blue.line_hex, "Credit"), (net, "Net")], columns=3)


def decisions(fig):
    """Discrete scenarios with piecewise-linear scores and a two-objective comparison."""
    colors = {k: fig.palette.assign(k, c).line_hex for k, c in
              zip("ABC", ("orange_brown", "green_darkgreen", "blue_darkblue"))}
    rows = [(i, f"Case {i}") for i in range(1, 5)]
    a = fig.panel(Axis(0, 100, 20, "Load (%)"), Axis(.4, 5.6, 1, labels=rows))
    for i, name in rows:
        load = [0, 50, 100]
        scores = {"A": [10+i, 4+i, i], "B": [3+i, 9-.4*i, 5], "C": [0, 3+i/2, 13-i]}
        fig.source(name + " synthetic scores", Load=load, **scores)
        for j, (lo, hi, winners) in enumerate(winner_segments(load, scores)):
            if len(winners) != 1:
                raise ValueError("Define an explicit tie style for a shared interval")
            k = winners[0]
            a.bar(f"{name} region {j+1} {k}", i, lo, hi, colors[k], height=.64)
    a.legend([(c, "Plan "+k) for k, c in colors.items()], columns=3)

    savings = [-3, -1, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    gain = [9, 3, 6, 8, 1, 7, 4, 2, 5, -1, 2, -2]
    fig.source("Synthetic objectives", Savings=savings, Gain=gain)
    keep = pareto_mask(savings, gain)
    b = fig.panel(Axis(-4, 12, 4, "CO₂ avoided (kg/h)"), Axis(-4, 14, 2, "Output gain (%)"))
    b.plot("No gain", [-4, 12], [0, 0], color=GRAY, dash=5, width=.65)
    b.plot("No savings", [0, 0], [-4, 11], color=GRAY, dash=5, width=.65)
    legend = []
    for status, label in [(False, "Dominated"), (True, "Non-dominated")]:
        points = [(x, y) for x, y, flag in zip(savings, gain, keep) if flag == status]
        idx = b.plot(label, *zip(*points), kind="points", hollow=not status, size=5.2)
        legend.append((idx, label))
    b.legend(legend, columns=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New output directory")
    parser.add_argument("--blank", action="store_true", help="Use an empty native Origin graph")
    parser.add_argument("--no-pdf", action="store_true")
    parser.add_argument("--decisions", action="store_true", help="Decision intervals and Pareto points")
    args = parser.parse_args()
    layout = "categories" if args.decisions else "quad"
    with journal(args.output, layout=layout, blank=args.blank, pdf=not args.no_pdf) as fig:
        (decisions if args.decisions else draw)(fig)
    print("Verified", args.output / "readback.json")


if __name__ == "__main__":
    main()
