const fs = require("fs"),
  { chromium } = require("@playwright/test"),
  path = require("path");
// Run from frontend after building. All requests are fulfilled locally or blocked.
const assert = require("node:assert/strict");
const [fixtures, build = "dist"] = process.argv.slice(2);
if (!fixtures)
  throw Error(
    "Usage: node tests/replay.cjs <saved-directory> [build-directory]",
  );
const d = path.resolve(fixtures);
const files = fs.readdirSync(d).filter((n) => n.endsWith("-view.json"));
assert(files.length, "No saved presentations");
(async () => {
  const b = await chromium.launch({
    headless: true,
    executablePath: process.env.CHROME_PATH,
    args: ["--disable-background-networking"],
  });
  try {
    const p = await b.newPage({ serviceWorkers: "block" });
    let j;
    await p.route("**/*", (r) => {
      const u = new URL(r.request().url()),
        s = u.pathname;
      if (
        u.origin !== "http://replay.invalid" ||
        r.request().method() !== "GET"
      )
        return r.abort();
      if (
        s === "/" ||
        /^\/assets\/[a-zA-Z0-9._-]+$/.test(s) ||
        s === "/wing.svg"
      )
        return r.fulfill({
          path: path.join(build, s === "/" ? "index.html" : s),
        });
      if (s === "/api/settings")
        return r.fulfill({
          json: {
            config: { configured: true },
            role: "user",
            organization: "offline",
            id: "readonly",
            tenant: "demo",
            name: "test",
          },
        });
      if (s.endsWith("/presentation")) return r.fulfill({ json: j });
      if (s.endsWith("/status"))
        return r.fulfill({
          json: { id: j.id, state: j.state, engine: "V5.1" },
        });
      return r.fulfill({ json: {} });
    });
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    for (const name of files) {
      j = JSON.parse(
        fs.readFileSync(path.join(d, name), "utf8").replace(/^\uFEFF/, ""),
      );
      await p.goto("about:blank");
      await p.goto("http://replay.invalid/#task/" + j.id);
      const l = p.locator(".v-overview-issue");
      await p.locator(".v-overview").waitFor({ timeout: 5500 });
      assert.deepEqual(errors, [], name);
      const actual = await l.evaluateAll((nodes) =>
        nodes.map((n) => [n.dataset.key, n.textContent]),
      );
      const compact = (s) => (s || "").replace(/\s/g, "");
      const standards = j.report.reading?.standardIssues || [];
      const expected = [
        ...j.report.issues.map((i) => ({ ...i, ...i.display })),
        ...standards.map((i) => ({ ...i, key: i.number })),
      ];
      assert.equal(actual.length, expected.length, name);
      for (const [idx, item] of expected.entries()) {
        const [key, text] = actual[idx];
        assert.equal(key, item.key, name);
        for (const field of ["title", "detail", "basis"]) {
          if (item[field])
            assert(
              compact(text).includes(compact(item[field])),
              name + " " + key + " " + field,
            );
        }
      }
      console.log(
        name,
        j.report.issues.length,
        "opinions",
        standards.length,
        "standard alerts",
      );
    }
  } finally {
    await b.close();
  }
})();
