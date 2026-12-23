import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

await import('./worker.js');
const core = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8'));
const deps = { ...core.dependencies, ...core.optionalDependencies };
const input = { count: 1, comments: [{ p: '1.05,1,16777215,test', m: 'ASS smoke' }] };
const v3 = Boolean(deps['@ani-uni/dan-any']);
if (v3 || deps['@dan-uni/dan-any-ext-ass']) {
  const converter = await import('./utils/dan-any.js');
  for (const backend of v3 ? ['wasm', 'js'] : ['legacy']) {
    if (v3) converter.setDanAnyBackendForTest(backend);
    const { data } = await converter.convertDanAny(input, 'ass');
    assert.match(data, /^Dialogue: [^,]*,0:00:01\.05,.*ASS smoke/m);
    if (v3) {
      assert.equal(converter.getDanAnyBackend(), backend);
      if (converter.configureDanAny) {
        const lite = await converter.convertDanAny(input, 'xml', {}, { mode: 'lite' });
        assert.match(lite.data, /ASS smoke/);
      } else {
        // v1.22.4 calls ad-offset, now implemented by the timeline plugin.
        const shifted = await converter.importSourceDanAny('dan_any.adapter.ddplay-json', input, {
          adDurationMs: 500, extractLikes: false,
        });
        assert.equal(shifted[0].t, 0.55);
      }
      const { parseLocalDanmu } = await import('./utils/local-danmu-parser.js');
      const xml = await converter.convertDanAny(input, 'xml');
      const parsed = await parseLocalDanmu(Buffer.from(xml.data), 'test.xml');
      assert.equal(parsed.comments[0].m, 'ASS smoke');
      const bytes = await converter.convertDanAny(input, 'danuni.v3.bundle');
      assert.ok(bytes.data.byteLength);
    }
  }
}
process.exit(0);
