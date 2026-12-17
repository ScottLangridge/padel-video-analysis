// The one number test of the analyses and insights (views have their own in views/kit/format.js:
// analyses never import views). Pure, no imports.
export const isNum = (x) => typeof x === "number" && Number.isFinite(x);
