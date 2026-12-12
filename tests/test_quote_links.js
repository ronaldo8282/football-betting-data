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
assert.strictEqual(
  links.safePolymarketUrl("https://polymarket.com/sports/ucl"),
  "https://polymarket.com/sports/ucl"
);
assert.strictEqual(
  links.safePolymarketUrl("https://polymarket.us/sports/uel/uel-amc-sun-2026-12-10"),
  "https://polymarket.us/sports/uel/uel-amc-sun-2026-12-10"
);
assert.strictEqual(
  links.safePolymarketUrl("https://polymarket.com/zh-hant/sports/soccer/sidebar/leagues/epl/games"),
  "https://polymarket.com/zh-hant/sports/soccer/sidebar/leagues/epl/games"
);
assert.strictEqual(links.safePolymarketUrl("http://polymarket.com/event/ucl-liv-por-2026-12-09"), "");
assert.strictEqual(
  links.resolveQuoteUrl({
    polymarket_url: "https://polymarket.us/sports/lal/lal-lev-ala-2026-12-12"
  }, []),
  "https://polymarket.us/sports/lal/lal-lev-ala-2026-12-12"
);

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

assert.strictEqual(feed.feed.wired, true);
assert.ok(feed.bets.length > 0, "polymarket feed should list recommendations");
assert.strictEqual(feed.source_spreadsheet_id, "1ltKtdutd5CQa6rOISUM7ogYFAKM9TFewG--NyQsE-gA");
assert.ok(JSON.stringify(feed).indexOf("1AZ97sWjCTJcFssnRZVnFC8xHOwns7MXs0GfzNoOaz94") < 0);
feed.bets.forEach(function (b) {
  assert.ok(b.status === "settled" || b.status === "pending");
  assert.ok(String(b.pick || "").indexOf("觀望") !== 0);
  if (b.polymarket_url) assert.ok(links.safePolymarketUrl(b.polymarket_url));
});

console.log("quote link tests passed");
