import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
const licenses = ["react", "react-dom", "scheduler", "lucide-react"].map(
  (pkg) =>
    pkg + "\n\n" + readFileSync("node_modules/" + pkg + "/LICENSE", "utf8"),
);
writeFileSync(
  "dist/licenses.txt",
  [readFileSync("../LICENSE", "utf8"), ...licenses].join("\n\n"),
);
const files = readdirSync("dist", { recursive: true, withFileTypes: true })
  .filter((f) => f.isFile() && f.name !== "sw.js")
  .map((f) => (f.parentPath + "/" + f.name).replaceAll("\\", "/").slice(5));
const hash = createHash("sha256");
for (const file of files)
  hash.update(file).update(readFileSync("dist/" + file));
writeFileSync(
  "dist/sw.js",
  `
const key='wordle-lab-${hash.digest("hex")}'
self.oninstall=e=>e.waitUntil(caches.open(key).then(c=>c.addAll(${JSON.stringify(files)})))
self.onactivate=e=>e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith('wordle-lab-')&&k!==key).map(k=>caches.delete(k)))))
self.onfetch=e=>{if(e.request.url.startsWith(self.registration.scope))e.respondWith(caches.open(key).then(async c=>await c.match(e.request.mode==='navigate'?'index.html':e.request,{ignoreVary:true})||fetch(e.request)))}
`,
);
