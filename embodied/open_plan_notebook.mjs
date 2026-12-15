// One fresh notebook per team and match. Trace version IDs make peer reads auditable.
export function createTeamNotebook(clock = Date.now) {
  const entries = new Map();
  const events = [];
  function record(actor, kind, data) {
    const id = events.length + 1;
    events.push({ id, ms: clock(), actor, kind, ...data });
    return id;
  }
  return {
    events,
    chat(actor, message) {
      record(actor, 'chat', { text: String(message).slice(0, 256) });
    },
    forBot(actor) {
      return {
        put(key, value) {
          if (typeof key !== 'string' || !key.length || key.length > 64) throw new Error('Expected a 1–64 character key');
          if (!entries.has(key) && entries.size >= 16) throw new Error('Notebook has 16 occupied keys');
          const json = JSON.stringify(value);
          if (typeof json !== 'string' || Buffer.byteLength(json) > 512) throw new Error('Expected up to 512 UTF-8 bytes of JSON');
          const version = record(actor, 'write', { key, value: JSON.parse(json) });
          entries.set(key, { json, version });
          return true;
        },
        read() {
          record(actor, 'read', { versions: [...entries.values()].map(item => item.version) });
          return Object.fromEntries([...entries].map(([key, item]) => [key, JSON.parse(item.json)]));
        },
      };
    },
  };
}
