# ChronoHarness paper

Open main.tex with pdfLaTeX. The generated tables and figures are included. For Overleaf, upload the contents of this folder and select main.tex. The report has four pages including references.

To recompute the results and compile from the repository root, use Python 3.11+ and a full TeX Live installation.

~~~sh
python3 paper/comparison.py
python3 paper/evidence.py
mkdir -p build/paper
cd paper
latexmk -norc -pdf -interaction=nonstopmode -halt-on-error -outdir=../build/paper main.tex
~~~

- Figure 1 uses Minecraft Java 1.21.4 client captures. Market is a recorded game. The other views are unscored illustrations. We placed short bridge segments in BedWars and partially filled the Prism board.
- Figure 2 and Table 2 come from [the four-task schedule](../results/coverage.csv). The generator checks assignments and example timelines against the event exports.
- Figure 3 and Table 1 use [48 timing records](../results/timing.jsonl.gz). Each line contains a model, map assignment, pair number, Live side, winner, clock boundaries, bed events and request windows with scheduled starts or skips. The script enumerates within-pair flips and checks the archived summary.
- Table 3 uses the 36 Market games in [the DeepSeek study](../results/study108.csv). The baseline contrast uses the first games of all twelve sequences. Compute differences before rounding.
- Fixed-program replay results and code mention counts are available as [aggregate statistics](../results/callback_summary.json). Private transcripts and model-written programs are omitted. The release permits checking scores and timing but cannot independently reconstruct every qualitative observation.
