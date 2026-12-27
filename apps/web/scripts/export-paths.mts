import { copyFile, readdir } from "node:fs/promises";
import { join, sep } from "node:path";

// On Windows Next 16.5 can emit chat/__next.chat/__PAGE__.txt even though its
// browser router requests chat/__next.chat.__PAGE__.txt. Keep the original too.
const root = process.env.SOURCEBOUND_RECORD_BUILD === "1" ? "dist" : "out";
await copyFile("../../fixtures/FASTAPI-LICENSE", join(root, "FASTAPI-LICENSE.txt"));
if (process.platform === "win32") {
  for (const path of await readdir(root, { recursive: true })) {
    const pieces = path.split(sep);
    const start = pieces.findIndex(name => name.startsWith("__next."));
    if (start < 0 || start === pieces.length - 1 || !path.endsWith(".txt")) continue;
    const target = join(root, ...pieces.slice(0, start), pieces.slice(start).join("."));
    await copyFile(join(root, path), target);
  }
}
