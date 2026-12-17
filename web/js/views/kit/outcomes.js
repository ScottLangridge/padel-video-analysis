// Shot outcome taxonomy for the views (pure data, no DOM).

/** Outcome encoding: colour AND shape, so it never relies on colour alone. */
export const OUTCOMES = [
  { id: "in", label: "In play", shape: "circle", cls: "pv-o-in" },
  { id: "winner", label: "Winner", shape: "diamond", cls: "pv-o-win" },
  { id: "out", label: "Out (left/right/back) or serve fault", shape: "cross", cls: "pv-o-out" },
  { id: "net", label: "Net", shape: "triangle", cls: "pv-o-net" },
  { id: "unknown", label: "Unknown", shape: "ring", cls: "pv-o-unk" },
];
export const outcomeGroup = (o) => (o === "in" || o === "winner" || o === "net" ? o
  : o === "fault" || o?.startsWith?.("out") ? "out" : "unknown");
