// Same compatibility patch as the reference repo: keep --json-schema, drop the conflicting --output-format json.
import fs from 'node:fs';
import path from 'node:path';
const sdkPath = path.resolve('node_modules', 'puku-agent-sdk', 'sdk.mjs');
if (fs.existsSync(sdkPath)) {
  let c = fs.readFileSync(sdkPath, 'utf8');
  const target = 'G.push("--json-schema",JSON.stringify(Q.outputFormat.schema)),G.push("--output-format","json");';
  if (c.includes(target)) {
    fs.writeFileSync(sdkPath, c.replace(target, 'G.push("--json-schema",JSON.stringify(Q.outputFormat.schema));'), 'utf8');
    console.log('[postinstall] patched puku-agent-sdk json_schema output');
  }
}
