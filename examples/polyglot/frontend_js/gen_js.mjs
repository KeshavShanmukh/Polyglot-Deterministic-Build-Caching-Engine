import fs from "node:fs";

const outPath = process.argv[2];
const ir = JSON.parse(fs.readFileSync("schema/schema_ir.json", "utf8"));
const lines = ["// Auto-generated deterministic JS models"];
for (const ent of ir.entities) {
  lines.push(`export const ${ent.name}Fields = ${JSON.stringify(ent.fields)};`);
}
fs.writeFileSync(outPath, lines.join("\n") + "\n", "utf8");

