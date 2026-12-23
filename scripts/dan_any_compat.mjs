// v1.22.4 uses the old plugin id. Its config export is mapped to TimelineConfigSchema.
import { createClient as create } from '../dist/index.js';
export * from '../dist/index.js';

function bridge(client) {
  const plugin = client.plugin.bind(client);
  client.plugin = (id, ...args) => plugin(
    id === 'dan_any.plugin.ad-offset' ? 'dan_any.plugin.timeline' : id, ...args,
  );
  return client;
}

export function createClient(...args) {
  const client = create(...args);
  return typeof client.then === 'function' ? client.then(bridge) : bridge(client);
}
