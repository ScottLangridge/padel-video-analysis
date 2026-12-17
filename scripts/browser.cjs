// Optional QA helper. Use from a Node REPL to keep the same page between clips.
const { randomUUID } = require('node:crypto');
const { mkdir } = require('node:fs/promises');
const { homedir } = require('node:os');
const path = require('node:path');

async function openBrowser({
  url = 'http://localhost:3000',
  viewport = { width: 1280, height: 800 },
  dir = path.resolve(__dirname, '../work/qa/browser'),
} = {}) {
  const { chromium } = require(require.resolve('playwright', {
    paths: [__dirname, path.join(homedir(), 'browser-tools')],
  }));
  const browser = await chromium.launch();
  const close = () => browser.close();
  try {
    const page = await browser.newPage({ viewport });
    await page.goto(url);
    async function record(actions) {
      const file = path.resolve(dir, randomUUID() + '.webm');
      await mkdir(path.dirname(file), { recursive: true });
      await page.screencast.start({ path: file, size: page.viewportSize() });
      try {
        await actions(page);
      } finally {
        await page.screencast.stop();
      }
      return file;
    }
    return { page, record, close };
  } catch (err) {
    await close();
    throw err;
  }
}

module.exports = { openBrowser };
