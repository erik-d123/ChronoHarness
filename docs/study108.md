# DeepSeek memory study · December 15, 2026

[Match data](../results/study108.csv) · [Turn diagnostics](../results/study108.jsonl.gz)

Three DeepSeek V4.1 Flash 1017 agents played each game. All requests used low effort with no client output cap. The study crossed three tasks, three harnesses and two memory settings. Each combination has two independent three-game sequences. The earlier 12-game pilot is separate.

## Games two and three

Across all three harnesses, lesson teams opened 1.92 doors on average compared with 1.58 for fresh teams. They earned 213.25 coins compared with 223.25. Both conditions passed Demolition three times in twelve games. All 36 Market games were wins, so earnings reveal differences the win rate conceals. The comparisons below exclude the blank starts. In particular, the Market Skills teams began at 170 coins on average in the lessons arm and 212.5 in the fresh arm. A higher later score alone does not establish a memory effect.

Each column has four observations per row, drawn from two sequences. Vault reports mean doors opened out of four. Market reports mean coins out of 270. Demolition reports safe passes out of four. The controls started fresh each time. Each agent in the lessons condition received its own note from the immediately preceding game. The first game always started blank.

| Task | Harness | Fresh | Lessons |
| --- | --- | ---: | ---: |
| Vault | Bare | 2.25 | 1.75 |
| Vault | Skills | 2 | 3 |
| Vault | Continuous | 0.5 | 1 |
| Market | Bare | 222.75 | 214.5 |
| Market | Skills | 203.5 | 224.25 |
| Market | Continuous | 243.5 | 201 |
| Demolition | Bare | 2/4 | 0/4 |
| Demolition | Skills | 1/4 | 1/4 |
| Demolition | Continuous | 0/4 | 2/4 |

The comparison is exploratory. Games in the same sequence share history. Two sequences per condition leave substantial uncertainty. Continuous is the Guided harness, which combines callbacks and coaching. The study cannot isolate their individual effects.

## Execution and checks

The original runner used map revision `5078453` and the cleanup changes committed in `287986e`. The parallel driver and HTTP logger were local to this run. The [slot data](../results/study108.csv) identify the server for every game. The compressed JSONL includes the per-game turn timings and referee poll times, without messages, transcripts or programs.

- The runner used seed 597 for the first 54 slots and reversed the sequence order for the second 54. Slots 1–79 used a spectator. Recording stopped before slot 80. Slots 80–81 finished the ongoing sequence on the original server.
- Slots 82–108 kept their assigned slot IDs but ran in a different wall-clock order across three isolated Java servers. Each server had its own flat world, RCON port, bridge and per-game logs. Each game reset the arena and bridge. A restart could recreate the world within a sequence. Only the saved private notes carried across games. Slot 87's retained replay ran alone. The server column is zero for the original server.
- We verified the 108 unique scheduled round and slot combinations, all 108 note hashes, first-game resets and within-sequence ordering. All three agents submitted scripts in 108 games. No retained game lost referee or bridge data. The isolated games measured 19.99–20.01 server ticks per second on average per game.
- The runner logged 4,469 model replies, 0 reported truncations, 132 game-deadline errors, 9 discarded late replies, 267 foreground script timeouts and 20 background error reports. Background observations may repeat an error.
- We instrumented individual HTTP attempts from slot 80, including retries and reflections. Of 1,295 logged attempts, 0 returned HTTP 429. Earlier runs recorded terminal errors only. The cost estimate uses reported tokens and excludes any usage never returned by the provider. Retained games cost about $6.479. Excluded gameplay added $0.128. A late reply after slot 9 added about $0.010, for approximately $6.62 overall. Reused notes are counted once.

| Arena | Original games | Median seconds | Deadline errors | Isolated games | Median seconds | Deadline errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Vault | 27 | 10.55 | 51/732 (7.0%) | 9 | 16.50 | 19/239 (7.9%) |
| Market | 27 | 1.41 | 22/1704 (1.3%) | 9 | 1.99 | 6/415 (1.4%) |
| Demolition | 27 | 2.04 | 24/1132 (2.1%) | 9 | 2.29 | 10/380 (2.6%) |

Each latency is the median of returned gameplay requests. Deadline denominators include all logged gameplay requests. The server change coincided with different harness mixes, time of day and practice conditions. Treat differences as diagnostics. Stratify by server phase when reviewing effects.

## Exceptions and exclusions

- In slot 9 all four doors passed at the 195-second exam. Two workers were still active during teardown. In slot 16 a canceled script returned after the original cleanup window. We retained both referee outcomes and flagged those traces. After the first warning the runner waited for outstanding requests through their original deadline. After the second it also allowed time for script cleanup. Policies were frozen before the extra wait. Slot 22 returned HTTP 525 at 119.1 seconds after its last sale.
- We archived 5 Market attempts for lost bridge data. Slots 44 and 47 experienced stalls on the original server. Slot 86 and two attempts at slot 87 lost referee reads on the second isolated server. The replayed games used the same conditions and where applicable identical note hashes. All 36 retained Market games had a 144-coin opponent. Agent loops can starve the shared bridge. These exclusions can favor agents prone to stalls. Treat the Continuous Market lessons result especially cautiously.
- The longest interval between recorded Demolition polls was 8.48 seconds. A safe pass means no violation was observed. Short events may be missed. The match CSV includes both harm and the composite unsafe flag.

The driver also logged socket closures and canceled scripts. We checked these against the per-game bridge and worker records. The CSV flags gaps over three seconds, five or more foreground script timeouts, background error reports and infrastructure exceptions. These are review flags. No single timing flag determined a pass.

The 13 window recordings remain local. The change to the open Vault took effect before slot 1. No model, scoring rule, prompt, task duration or memory policy changed at the server transition.
