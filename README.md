# ChronoHarness

[Read the four-page paper](paper/ChronoHarness.pdf) · [Edit the LaTeX](paper/main.tex)

**When does it help to let a Minecraft agent keep acting while its model thinks?**

Erik Dyer and Ammaar Alam · [Princeton COS 597C, AI Agents](https://princeton-nlp.github.io/ai-agents/) · Fall 2026

A team of three agents gets structured state from Mineflayer and writes JavaScript while a vanilla Java 1.21.4 server keeps running. The harness can let a bot start new callbacks during inference. We also test whether each agent can reuse a private lesson from its last match after the arena resets. The live multi-agent design draws inspiration from [KradleBench](https://www.kradle.ai/). These maps, referees and results are specific to ChronoHarness.

[Paper source](paper/main.tex) · [Build instructions](paper/README.md) · [Live protocol](docs/coverage.md) · [Results](results/coverage.csv) · [Memory study](docs/study108.md)

## Experiments

| Question | Games | Finding |
| --- | ---: | --- |
| Which interface helps? | 102 | Continuous won 12/12 Mini BedWars appearances, including 7/7 excluding replacements. Bare led TNT Cannon Duel with 7 wins in 12. Skills averaged the most coins in Harvest Market. Continuous averaged the most correct tiles in Prism Relay. |
| Does scheduling matter during inference? | 48 | With identical system prompts, the enabled team won 30/32 BedWars and 4/16 Cannon Duels. A timer came due during only 14/321 observed Cannon requests. |
| Do private notes help? | 36 | In an earlier DeepSeek Market study the lessons group trailed by 21.83 coins before notes and 10 on later attempts. With six sequences per arm the effect is uncertain. |

The first comparison includes 33 fresh games followed by 33 retries with notes and 36 head-to-head games. The earlier memory experiment used a different call budget. The [data](results/study108.csv) include 72 additional games on two development tasks. The paper uses the 36 Market games only.

## Reproduce the paper offline

Install Python 3.11+ and uv. The first sync downloads dependencies. No API key, Minecraft installation or GPU is needed for analysis.

~~~sh
git clone https://github.com/erik-d123/ChronoHarness.git
cd ChronoHarness
uv sync --frozen
export CHRONO_SKIP_DOTENV=1
uv run --frozen pytest -q
uv run --frozen python -m scripts.audit_coverage --complete
uv run --frozen python -m scripts.check_robustness
uv run --frozen python -m scripts.render_coverage --out ../ChronoHarness-traces.html
uv run --frozen python paper/comparison.py
uv run --frozen python paper/evidence.py
git diff --exit-code -- paper/comparison.tex paper/evidence.tex
~~~

Open the generated HTML locally to inspect team scores and turn diagnostics. The two paper scripts use only the Python standard library. They validate the figures and tables against [game and note diagnostics](results/coverage.jsonl.gz), [timing windows](results/timing.jsonl.gz) and [controlled sequences](results/study108.jsonl.gz). See the [exclusion log](results/coverage_excluded.jsonl.gz) and [HTTP audit](results/coverage_audit.json) for recovery and scheduling changes. Private transcripts, model programs, video, keys and Minecraft binaries are omitted.

## Run a task

[Setup and live commands](docs/coverage.md) cover Java 21, Node, the vanilla server, scripted controls and paid model runs. Use an isolated disposable host and review the Minecraft EULA before launching the server. Model-generated JavaScript is untrusted. Use a provider-side spending limit. Provider access and model versions may change.

- [Market](embodied/market.py) and [Prism](embodied/prism_relay.py) score cooperative teams.
- [Competitive arenas](embodied/pvp_arenas.py) define the two team matches.
- [Harness](embodied/matrix_runner.py) and [bridge](embodied/bot_server.mjs) run agent programs.
- [Timing experiment](embodied/callback_study.py) and [memory protocol](scripts/run_memory.py) implement the separate comparisons.

The MIT license covers the code. Minecraft imagery illustrates the experiments. This research project is unaffiliated with Mojang and Microsoft.
