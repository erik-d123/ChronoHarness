"""Scene plans of the scout-handoff study, shared by the live runner, the generator and the analyses."""
from itertools import product
import random

from embodied.signal_design import COLORS, lane_orders

CHANNELS = ("isolated", "live_chat", "chat_history", "json_plan", "map_clock")
# the published primary and transfer runs
SEED = 59714
# team ids of programs written from the independent-colors brief end with this
VARIABLE = "-variable"
ORACLE = """function step(o,s){
 if(o.role==='scout') return {text:[o.station,o.epoch,o.color].join(' '),value:{epoch:o.epoch,color:o.color}};
 function remember(st,e,c){if(e===1)s[st]=c;}
 for(const msg of [...o.history,o.message]) if(msg){const [st,e,c]=msg.split(' ');remember(st,+e,c);}
 for(const [st,v] of Object.entries(o.plan))remember(st,v.epoch,v.color);
 for(const x of Object.values(o.index))remember(x.station,x.epoch,x.value.color);
 return o.phase==='GO'?(s.WEST&&s.EAST?(s.WEST===s.EAST?'LEFT':'RIGHT'):null):null;
}"""


def design(seed):
    rng = random.Random(seed)
    scenes = list(product(COLORS, COLORS, ("WEST", "EAST"), (False, True), (False, True)))
    rng.shuffle(scenes)
    # Rotate physical positions within shuffled batches; all conditions see each scene simultaneously.
    for i, ((w, e, change, relief, backfill), channels) in enumerate(zip(scenes, lane_orders(rng, CHANNELS))):
        yield {"scene": i, "final": [w, e], "change": change, "handoff": relief, "backfill": backfill,
               "channels": channels}


def transfer_design(seed):
    rng = random.Random(seed)
    stimuli = list(product(COLORS, repeat=4))
    rng.shuffle(stimuli)
    for i, ((w0, e0, w1, e1), channels) in enumerate(zip(stimuli, lane_orders(rng, CHANNELS))):
        yield {"scene": i, "initial": [w0, e0], "final": [w1, e1], "handoff": True,
               "backfill": True, "channels": channels}
