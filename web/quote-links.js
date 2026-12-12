/* Resolve a Polymarket quote URL for one recommendation.
   A bet may carry polymarket_url (or polymarket_slug) itself, and/or
   match an entry in polymarket-links.json. When both a moneyline event
   and a "<slug>-more-markets" event are known, the more-markets page is
   used because that is where the spread lines live. Stored https URLs on
   polymarket.com and polymarket.us are kept, including polymarket.us
   sports links. Anything else is ignored so the line stays plain text. */
(function (root) {
  var EVENT_BASE = "https://polymarket.com/event/";
  var SLUG = /^[A-Za-z0-9][A-Za-z0-9-]{0,180}$/;

  function safePolymarketUrl(raw) {
    var s = String(raw == null ? "" : raw).trim();
    if (!s) return "";
    if (s.indexOf("https://") !== 0 && s.indexOf("http://") !== 0) {
      if (!SLUG.test(s)) return "";
      s = EVENT_BASE + s;
    }
    var u;
    try { u = new URL(s); } catch (e) { return ""; }
    if (u.protocol !== "https:") return "";
    var host = u.hostname.toLowerCase();
    var apex = "";
    if (host === "polymarket.com" || host === "www.polymarket.com") apex = "polymarket.com";
    else if (host === "polymarket.us" || host === "www.polymarket.us") apex = "polymarket.us";
    else return "";
    if (u.username || u.password) return "";
    var parts = u.pathname.split("/").filter(function (p) { return p; });
    if (!parts.length) return "";
    if (apex === "polymarket.com" && parts.length === 2 && parts[0] === "event") {
      if (!SLUG.test(parts[1])) return "";
      return EVENT_BASE + parts[1];
    }
    return "https://" + apex + "/" + parts.join("/");
  }

  function isMoreMarkets(url) {
    return /-more-markets$/.test(url);
  }

  function pushUrl(list, raw) {
    var u = safePolymarketUrl(raw);
    if (u && list.indexOf(u) < 0) list.push(u);
  }

  function urlsFromRecord(rec) {
    var list = [];
    if (!rec || typeof rec !== "object") return list;
    pushUrl(list, rec.polymarket_url);
    pushUrl(list, rec.more_markets_url);
    pushUrl(list, rec.polymarket_moneyline_url);
    pushUrl(list, rec.moneyline_url);
    if (rec.polymarket_slug) pushUrl(list, rec.polymarket_slug);
    return list;
  }

  function preferQuote(urls) {
    var i;
    for (i = 0; i < urls.length; i++) if (isMoreMarkets(urls[i])) return urls[i];
    return urls.length ? urls[0] : "";
  }

  function normName(s) {
    return String(s || "").replace(/\s+/g, "").toLowerCase();
  }

  function findLink(raw, links) {
    var i, L, byTeams = [];
    var id = String((raw && raw.id) || "");
    var date = String((raw && raw.date) || "");
    var home = normName(raw && raw.home);
    var away = normName(raw && raw.away);
    var fixture = normName((raw && raw.fixture) || ((raw && raw.home) || "") + "vs" + ((raw && raw.away) || ""));
    links = links || [];
    if (id) {
      for (i = 0; i < links.length; i++) {
        L = links[i];
        if (L && L.id && String(L.id) === id) return L;
      }
    }
    for (i = 0; i < links.length; i++) {
      L = links[i];
      if (!L) continue;
      if (L.date && date && String(L.date) !== date) continue;
      if (home && away && normName(L.home) === home && normName(L.away) === away) return L;
      if (fixture && normName(L.fixture) === fixture) return L;
    }
    for (i = 0; i < links.length; i++) {
      L = links[i];
      if (L && home && away && normName(L.home) === home && normName(L.away) === away) byTeams.push(L);
    }
    if (byTeams.length === 1) return byTeams[0];
    return null;
  }

  function resolveQuoteUrl(raw, links) {
    if (!raw) return "";
    var urls = urlsFromRecord(raw).concat(urlsFromRecord(findLink(raw, links)));
    var seen = [];
    urls.forEach(function (u) { if (seen.indexOf(u) < 0) seen.push(u); });
    return preferQuote(seen);
  }

  var api = {
    safePolymarketUrl: safePolymarketUrl,
    resolveQuoteUrl: resolveQuoteUrl
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.QuoteLinks = api;
})(typeof window !== "undefined" ? window : globalThis);
