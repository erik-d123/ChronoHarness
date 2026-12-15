# Task and harness guide

Start with the [four tasks in the paper](coverage.md). The earlier studies below use different harnesses and scoring rules. Keep their scores separate from the 102-game comparison.

| Study | Implementation | Question |
| --- | --- | --- |
| Timed builds and trading | [Prism](../embodied/prism_relay.py), [Market](../embodied/market.py) | Can a team adapt to a new row or price change? |
| Additional tasks | [Vault and Demolition](../embodied/new_tasks.py), [other arenas](../embodied/hard_tasks.py) | Can a team remember a layout or meet a safety constraint? |
| Individual controls | [Signal Sprint and Cipher Lock](../embodied/console_tasks.py), [Freight](../embodied/freight_switch.py) | Can a controller respond to a sequence of cues? |
| Signal Relay | [Design](../embodied/signal_design.py), [runtime](../embodied/signal_relay.py) | How much information survives between observations? |
| Team Relay | [Design](../embodied/team_relay_design.py), [runtime](../embodied/team_relay.py) | Can teammates share a cue and act on it? |
| Dispatch | [Reservation study](../embodied/reservation_study.mjs) | Can agents agree on a route before moving? |
| Shared plans | [Open Plan](../embodied/open_plan_study.py) | Do teammates actually read each other's plans? |

Run the portable checks after setup from the [README](../README.md).

~~~sh
uv run --frozen pytest -q -rs
node --test tests/*.mjs
~~~

The older replay and analysis tools accept historical logs or programs. Those private inputs are excluded here. Six Python checks and one Node check report skips for missing archives. The paper checks use the published data and require no private inputs. Cloud runners require separate provider setup and may incur charges.

## Track 1: Deterministic RCON Suite (`chronoharness/tasks/`)

11 tasks across 3 families, evaluated with up to 6 iterative attempts per episode:

| Family | Task ID | Objective |
| :--- | :--- | :--- |
| `cannons` | `cannon_safe_launch` | Build a water-buffered TNT cannon that fires past `x=18` without damaging itself |
| `cannons` | `cannon_range_28` | Hit the target bay centered at `x=28` with an intact cannon |
| `cannons` | `cannon_range_42` | Long-range ballistic shot hitting `x=42` with an intact cannon |
| `cannons` | `cannon_over_wall` | Clear a mid-course obstacle wall and destroy the target behind it |
| `cannons` | `cannon_elevated` | Hit an elevated target platform above launch height |
| `redstone_timing` | `redstone_exact_delay` | Deliver a redstone rising edge to the output lamp after an exact tick delay |
| `redstone_timing` | `redstone_double_pulse` | Emit two distinct pulses separated by a target tick interval |
| `redstone_timing` | `redstone_sync_dual_lamp` | Light the north lamp at tick 8-16 and the south lamp 14-20 ticks after it |
| `live_timing` | `live_manual_cannon_30` | Ignite propellant then payload at the exact tick offset in real-time 20 TPS |
| `live_timing` | `live_manual_airburst` | Detonate a launched TNT shell mid-air inside a target volume |
| `live_timing` | `live_minecart_gate` | Open a powered gate during the narrow tick window a moving minecart crosses |

## Track 2: Embodied Multi-Agent Suite (`embodied/tasks.py`)

3 real-time 20 TPS survival tasks evaluating 1 vs. 2–3 bots:

| Task ID | Time Limit | Objective |
| :--- | :---: | :--- |
| `skybase_lava` | 80s | Build an elevated platform (`y=6`, ≥16 blocks) with all bots safely on top before lava floods `y=0..2` at `t=50s` |
| `bridge_dual_switch` | 80s | Bridge a lava chasm and flip two levers 8 blocks apart within a 2.0s window (a lever flipped alone resets after 2.0s) |
| `cannon_siege` | 85s | Load propellant + payload into a pre-built cannon bay and synchronize `flint_and_steel` ignition to breach the fortress at `x=32` |

## Track 3: Pure Raw-JS Combat & Siege Arenas (`embodied/combat_tasks.py`)

Open-ended arenas testing whether modern models can coordinate and engineer directly in raw Mineflayer JavaScript (`mode=raw`, zero pre-built skills) versus with built-in helpers (`mode=skills`):

| Task ID | Time Limit | Objective |
| :--- | :---: | :--- |
| `nightfall_siege` | 90s | Survive 3 escalating midnight waves of zombies, skeletons, and creepers while maximizing kills |
| `fortress_tnt_raid` | 100s | Breach a red-wool fortress behind a 13-block lava moat defended by 2 armored skeleton archers (cannon bay + cobble/TNT provided) |
| `scratch_cannon_siege` | 120s | Start on an empty deck facing an unbridgeable lava moat (cobble bridges cleared every tick) and build a working water-buffered TNT cannon from scratch to hit the `x=30` fortress |

## Live team arenas

Three bots per side play BedWars or race to breach the opposing wool core in TNT Cannon Duel. A third arena sends four waves of mobs at a cooperative team. Both PvP teams get the map coordinates, equipment, rules and raw Mineflayer API. Cannon Duel also provides a construction hint. The team board adds information about roles, objectives, health and equipment to the ordinary observation. The older Board + 10 Hz prompt also offered a code library. [Arena definitions](../embodied/pvp_arenas.py) · [Runtime and prompts](../embodied/arena_harness.py)
