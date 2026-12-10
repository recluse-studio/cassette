# stage_memory_bound.py — Stage 3 measurement helper: real MLX peak of Cassette's ADAPTER_SFT objective against the Q47 training bound; depends on tests/stage_experiment.py, store.py.
# the deepest adapter window and on the shallowest) against candidate bounds; writes nothing to the cartridge.
import json, sys, time
sys.path.insert(0, '/Volumes/LaCie/drewwiberg-lacie/cassette'); sys.path.insert(0, '/Volumes/LaCie/drewwiberg-lacie/cassette/tests')
import stage_experiment as se
from store import recover_generation
import mlx.core as mx, random
cart, run, layers, out = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), sys.argv[4]
root = recover_generation(se.Path(cart)).root_digest
split = json.load(open(run + '/split.json'))
examples = sorted(split['train'] + split['heldout'], key=lambda e: -len(e['sequence']['tokens']))[:3]
runtime, profile = se._runtime(se.Path(cart), root, len(examples[0]['sequence']['tokens']), 'stage-membound')
g = runtime.graph
declared, avail = runtime.declared_peak_bytes, runtime.available_bytes
runtime.available_bytes = 1 << 62   # measurement only: let the objective run so its real peak can be observed
names = se._targets(runtime, ['down'], layers)
adapters = se._adapters(runtime, names, 8, 1.0, 20261206)
window = max(runtime._factor_shape(n, r) for n, r in adapters.items())
rows = []
for e in examples:
    for target in (names[0], names[-1]):
        mx.clear_cache(); mx.reset_peak_memory()
        t = time.monotonic()
        runtime.objective('ADAPTER_SFT', {'sequence': e['sequence']}, adapters, differentiate=target)
        rows.append({'tokens': len(e['sequence']['tokens']), 'target': target, 'peak': mx.get_peak_memory(),
                     'seconds': time.monotonic() - t})
T = runtime.horizon
widest = max(g['hidden_size'], g['intermediate_size'], g['vocabulary_size'])
record = {'cartridge': cart, 'nodes': len(g['nodes']), 'layers': g['layers'], 'horizon': T,
          'parameter_bytes': g['parameter_bytes'], 'declared_peak_bytes': declared, 'available_bytes': avail,
          'window_bytes': window, 'current_bound': declared * 4 + window * 3,
          'capture_style_bound': declared + len(g['nodes']) * T * widest * 4 + window * 3,
          'measured': rows, 'max_measured_peak': max(r['peak'] for r in rows), 'mlx_active_after': mx.get_active_memory()}
json.dump(record, open(out, 'w'), indent=1)
print({k: record[k] for k in ('nodes', 'horizon', 'parameter_bytes', 'declared_peak_bytes', 'available_bytes',
                              'current_bound', 'capture_style_bound', 'max_measured_peak')})
