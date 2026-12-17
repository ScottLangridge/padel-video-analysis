// The insight rules, in no particular order (the engine ranks their findings).
// Add a rule: write it in one of these files (or a new one) and list it here (docs/ANALYSES.md).
import formations from "./formations.js";
import net from "./net.js";
import shots from "./shots.js";
import errors from "./errors.js";
import serve from "./serve.js";
import partnerships from "./partnerships.js";
import pressure from "./pressure.js";
import stamina from "./stamina.js";
import returns from "./returns.js";
import coordination from "./coordination.js";
import reaction from "./reaction.js";

export const rules = [...partnerships, ...serve, ...formations, ...net, ...shots, ...errors, ...pressure, ...stamina, ...returns, ...coordination, ...reaction];
export const rulesById = Object.fromEntries(rules.map((r) => [r.id, r]));
