# Four tasks, three interfaces, six models

[KradleBench](https://www.kradle.ai/bench/methodology) inspired the live team builds, economy and competitive settings. Here the intervention is the agent interface. We wrote the maps, prompts, referees and scripted opponents. Scores from the two projects are separate.

## What changes

Bare agents write Mineflayer JavaScript. Skills adds helpers, a board and chat. Both stop foreground scripts after 12 seconds. Data can survive in memory, but a saved function may refer to a bot proxy that closed at the end of its turn. Continuous adds persistent callbacks and coaching. It can run installed code during inference. These are bundled interventions. See [the timing experiment](../paper/timing.tex) for a direct test of callback dispatch.

All six models have five gameplay requests per bot. Early termination, deadlines and failed calls can reduce the number of usable scripts. A fast agent can exhaust the allowance before the last scoring event. An installed program can continue acting. This design measures performance under both a clock and a request constraint. No client output-token limit is set.

The models are Claude Opus 5.5, Claude Sonnet 5.5, GPT-6.1 Sol, GPT-5.6 Terra, Gemini 4 Neon and DeepSeek V4.1 Flash 1017. The [108-game study](study108.md) already covers Market for DeepSeek with a different request budget. Keep its results separate. The CSV identifies exact provider IDs. The adapter requests low reasoning effort for Sol, Neon and DeepSeek. The remaining models use provider defaults.

## The 102-game schedule

| Arena | Games | Objective |
| --- | ---: | --- |
| Harvest Market | 30 | Three farmers have 120 seconds to beat a 144-coin scripted opponent. The premium crop switches at 60 seconds. Compare coins even among wins. |
| Prism Relay | 36 | Three specialists copy a 6 × 5 mosaic with different colors of wool. A new row appears every 17 seconds. Count exact tiles by 90 seconds and tiles correct at the first poll eight seconds after each reveal. All 30 final tiles pass. |
| Mini BedWars | 18 | Two three-player teams protect their beds and eliminate the opposing team. The deadline tiebreak compares bed state, survivors and deaths. |
| TNT Cannon Duel | 18 | Two three-player teams compete on opposite sides. The referee compares missing core blocks from any cause at the endpoint. |

Market uses the five non-DeepSeek models and Prism uses all six. Each model plays each harness in a two-game sequence on each applicable map. Each bot starts blank. Between games the same model receives its own recorded turns and the team outcome. An extra inference call asks for a private note of up to 150 words. The length is a request. The next game receives this note on each turn. Only the three saved notes cross the reset. The exporter matches the notes to the saved files, recipients and SHA-256 digests. A note can encode specific solutions to the fixed map. Attempt order and memory coincide. Use the separate [controlled DeepSeek study](study108.md) for a comparison with repeated fresh starts.

For each competitive arena each model plays all three pairings of interfaces. Both teams use the same model. Each interface plays once on red and once on blue per model. For each pair, three models play each orientation, reversed on the other map. A match is one observation, even when all six bots act. The export's score is from red's perspective. A draw is half a point. A single game per pairing cannot establish a model ranking. The maps are fixed across models.

The new competitive games mark simultaneous eliminations or equal threshold scores on one poll as draws. During the 3.5-second respawn delay the referee switches a waiting player to spectator mode. Team boards are private. Ordinary chat can be overheard by opponents with chat enabled. A terminal objective ends play immediately. At timeout, the runner stops actions and takes a final scan. The earlier timing study used a different endpoint rule and kept its original tie handling.

## Run locally

Use Python 3.11+, uv, Java 21 and Node 20+ on a POSIX host. For live play, review the Minecraft EULA before running. The temporary server launcher writes its acceptance file automatically. Supply the vanilla 1.21.4 server jar at `mc_data/minecraft_server.1.21.4.jar` (SHA-1 `4707d00eb834b446575d89a61a11b5d548d8c001`). No Minecraft client or recording is required. Use a disposable environment for model-written code.

```sh
uv sync --frozen
npm ci --prefix embodied
export CHRONO_SKIP_DOTENV=1
uv run python -m scripts.check_pvp_matrix
uv run python -m scripts.check_prism --out /tmp/prism.json
uv run python -c 'from scripts.coverage import main_blocks, opponent; print([(m,t,h,opponent(m,t,h)) for m,t,h in main_blocks()])'
```

The [scripted Prism control](../results/prism_controls.json) uses three real clients. It tests a complete build, a wrong color and a reset. [Market controls](../tests/test_memory_market.py) cover inventory, sale location and the price transition. Scripted controls are excluded from model results.

For paid runs only, inject an authorized Prime Inference token as `PRIME_FRIEND_API_KEY` with a secret manager. Use one private output directory outside the checkout across phases. It holds transcripts, cumulative token costs, per-request HTTP status and per-lane lifecycle logs. Run only one driver per directory. Lane i uses game port 25800+i, RCON 25830+i and a separate Node process on 3400+i. Each lane gets an isolated world and resets the arena between games.

```sh
export RUN_DIR="$(mktemp -d)"
uv run python -m scripts.coverage --out "$RUN_DIR" --lanes 8 --budget 100 --phase coop
uv run python -m scripts.coverage --out "$RUN_DIR" --lanes 8 --budget 100 --phase pvp
uv run python -m scripts.audit_coverage --raw "$RUN_DIR" --main --complete --out /tmp/coverage-results
```

Create a file named `pause` in the run directory to stop dispatch after active games. Move it away and repeat the same command to resume missing games. HTTP 429 stops dispatch. Reduce the lane count before resuming. New games stop at 90% and new calls at 93% of the estimated budget. The estimate includes returned token usage. Timeouts, incomplete responses and requests already in flight can make provider charges differ. Use a provider-side limit for a hard ceiling.

## Separate development runs

Earlier solo probes used Signal Sprint and Cipher Lock. Neither contributes to the four-task results. Prime listed GPT-6.2 Sol but returned 404 in the probe. We verified GPT-6.1 Sol before the main study. Startup troubleshooting included a Qwen pilot, fixing swapped outcome fields and correcting a three-recipient validator for solo notes. The probe ledger also includes a reflection timeout and replay costs. These entries remain in overall usage, separate from the main schedule. No scores determined these exclusions.

## Replays and sensitivity checks

Eight lanes ran the initial schedule. Six BedWars assignments lost at least one referee state read. We set those attempts aside regardless of the provisional winner. Three of the six failed this check again at three lanes. The affected pairings were Opus Bare vs Skills, Opus Skills vs Continuous, Sonnet Bare vs Continuous, Terra Bare vs Continuous, Terra Continuous vs Skills and DeepSeek Continuous vs Skills. The [excluded diagnostics](../results/coverage_excluded.jsonl.gz) retain preliminary results, turn timing, cost and error counts. Never count these provisional winners as additional games.

The Node bridge shares one event loop among six clients. In the Terra failures we observed tight loops awaiting helpers that can resolve without waiting for I/O. A chain of immediate promises can starve timers and referee requests. Node also reported heap exhaustion. Reducing concurrency alone did not resolve this. We tested an optional scheduling change with an immediate-result loop, a burst test and two six-client scripted games. With `CHRONO_FAIR_CALLS=1`, the 33rd asynchronous skill call in a single event-loop turn yields via `setImmediate` before continuing. This applies per sandbox. It cannot preempt arbitrary user code. We enabled it for the three unresolved pairings only. The CSV records `fair_calls`. No prompt, match clock or scoring rule changed during these replays.

To reproduce the recovery procedure, after each completed phase run the following inspection. Apply it only to a private run directory. The second command moves records with missing PvP referee reads into its excluded subdirectory. The driver then fills only missing slots. The last two commands were needed only after more failed reads at three lanes.

```sh
uv run python -m scripts.archive_referee_losses --raw "$RUN_DIR"
uv run python -m scripts.archive_referee_losses --raw "$RUN_DIR" --apply
uv run python -m scripts.coverage --out "$RUN_DIR" --lanes 3 --budget 100 --phase pvp
uv run python -m scripts.archive_referee_losses --raw "$RUN_DIR" --apply
CHRONO_FAIR_CALLS=1 uv run python -m scripts.coverage --out "$RUN_DIR" --lanes 3 --budget 100 --phase pvp
```

Replaying may favor agents prone to stalls. Run `uv run python -m scripts.check_robustness` on the committed results to remove all affected pairings, remove only games using the scheduling change, or restrict to gaps no longer than one 3.5-second respawn interval. The latter threshold is a post hoc diagnostic. The output counts wins, draws and losses from each interface's perspective. Each game appears in two records. Removing pairings breaks balance.

Some successful reads came late. Each poll takes sequential state readings, so a long interval can hide transient events. One Neon Market game had a 6.238-second gap from 51.768 to 58.006 seconds. The price switch registered at 60.1 seconds. All sales reconcile, but we cannot rule out a missed visit. The game-level tick rate includes setup, including the Market build freeze. Game deadlines are separate from output-token limits. A DeepSeek first reply in Cannon Duel arrived at 52.58 seconds after the game ended at 51.3. We kept that result and flagged the absent script.

## Final audit

The [ledger summary](../results/coverage_audit.json) covers 111 scheduled-slot attempts, of which 102 were retained and nine lost referee data. We observed 1,971 HTTP successes across gameplay and notes, four read timeouts, a recovered connection error and zero rate limits. The 102 retained games have 1,702 gameplay replies and 99 verified notes. We found zero interface mismatches in 1,709 observations, zero reported output truncations, four request deadlines, 97 replies after play stopped and 71 foreground script timeouts. A background error can appear in several observations. Eleven games had a referee gap over three seconds. The filtered comparisons are descriptive because the chance of a gap may itself depend on the program.

The returned-token estimate was $40.25 for retained games and notes, $5.17 for excluded attempts and $3.03 for earlier development in this ledger, or $48.44 before rounding the components. Unmetered calls and availability probes may affect the bill. Earlier studies used separate ledgers.

| Arena | Bare W/D/L | Skills W/D/L | Continuous W/D/L |
| --- | ---: | ---: | ---: |
| BedWars | 3/0/9 | 3/0/9 | 12/0/0 |
| BedWars without replayed pairings | 2/0/7 | 3/0/5 | 7/0/0 |
| BedWars without replayed pairings or gaps over 3.5 s | 2/0/5 | 2/0/5 | 6/0/0 |
| Cannon Duel | 7/1/4 | 4/2/6 | 4/3/5 |
| Cannon Duel without gaps over 3.5 s | 5/0/3 | 3/1/2 | 2/1/5 |

The tests and diagnostics check the recorded outcome against saved state. They cannot certify all events between polls or attribute missing blocks to an individual player. In particular, a reply can arrive after an early objective win. Only 57 of 99 notes were at or below the requested 150 words.
