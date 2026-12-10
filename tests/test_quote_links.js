const assert = require("assert");
const path = require("path");
const links = require(path.join(__dirname, "..", "web", "quote-links.js"));
const catalog = require(path.join(__dirname, "..", "web", "polymarket-links.json"));
const feed = require(path.join(__dirname, "..", "web", "polymarket.json"));

const MORE = "https://polymarket.com/event/ucl-liv-por-2026-12-09-more-markets";
const MONEY = "https://polymarket.com/event/ucl-liv-por-2026-12-09";

assert.strictEqual(links.safePolymarketUrl(MORE), MORE);
assert.strictEqual(links.safePolymarketUrl("javascript:alert(1)"), "");
assert.strictEqual(links.safePolymarketUrl("https://example.com/event/ucl-liv-por-2026-12-09"), "");
assert.strictEqual(links.safePolymarketUrl("https://polymarket.com/sports/ucl"), "");

const liv = {
  id: "2026-12-10-168",
  date: "2026-12-10",
  home: "利物浦",
  away: "波圖",
  fixture: "利物浦 vs 波圖"
};
assert.strictEqual(links.resolveQuoteUrl(liv, catalog.links), MORE);

assert.strictEqual(
  links.resolveQuoteUrl(Object.assign({ polymarket_url: MONEY }, liv), catalog.links),
  MORE,
  "more-markets wins over a moneyline URL on the bet"
);

assert.strictEqual(
  links.resolveQuoteUrl({
    id: "other",
    date: "2026-12-10",
    home: "史特加",
    away: "里爾",
    fixture: "史特加 vs 里爾"
  }, catalog.links),
  ""
);

assert.strictEqual(
  links.resolveQuoteUrl({
    polymarket_slug: "uel-olm-cel1-2026-12-10-more-markets"
  }, []),
  "https://polymarket.com/event/uel-olm-cel1-2026-12-10-more-markets"
);

assert.deepStrictEqual(feed.bets, []);
assert.strictEqual(feed.feed.wired, false);

console.log("quote link tests passed");
