// Usage: node rec.cjs <url> <seconds> <outdir> [jsAfterLoad]
// Like /home/scott/browser-tools/record.cjs, but with a URL, a duration and a start action.
const {chromium} = require('/home/scott/browser-tools/node_modules/playwright');
const [url, secs, outdir, action] = process.argv.slice(2);
(async () => {
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({viewport: {width: 1280, height: 800}, recordVideo: {dir: outdir, size: {width: 1280, height: 800}}});
    const page = await context.newPage();
    const t0 = Date.now();
    await page.goto(url, {waitUntil: 'load', timeout: 15000});
    await page.waitForFunction(() => window.padel && window.padel.player, null, {timeout: 15000});
    await page.waitForTimeout(2500); // video load + seek settle
    if (action) await page.evaluate(action);
    const tStart = (Date.now() - t0) / 1000;
    await page.waitForTimeout(Number(secs) * 1000);
    const video = page.video();
    await context.close();
    console.log(JSON.stringify({path: await video.path(), action_at_s: tStart}));
  } finally { await browser.close(); }
})().catch(e => { console.error(e.message); process.exitCode = 1; });
