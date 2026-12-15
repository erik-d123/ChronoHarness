// Immediate asynchronous results can form an unbounded microtask chain.
// Yield only when a client bursts past the allowance in a single event-loop turn.
export function fairCalls(helpers, limit = 32) {
  let count = 0;
  let boundary;
  const wrapped = {};
  for (const [name, fn] of Object.entries(helpers)) {
    // Chat is synchronous and callers use its immediate return value.
    if (name === 'chat') {
      wrapped[name] = fn;
      continue;
    }
    wrapped[name] = (...args) => {
      if (!count) {
        boundary = new Promise(resolve => setImmediate(() => {
          count = 0;
          resolve();
        }));
      }
      if (++count <= limit) return fn(...args);
      return boundary.then(() => wrapped[name](...args));
    };
  }
  return wrapped;
}
