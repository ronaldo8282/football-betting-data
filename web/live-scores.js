/* Live scores + provisional ("暫計") return for pending picks.
   Reads the free public ESPN scoreboard JSON (no key, CORS *) for the
   leagues/dates that pending picks fall on, matches events to picks by
   kickoff time + both teams (Chinese sheet names mapped to ESPN names
   below), and computes what the pick would return if the match ended
   at the current score. Provisional figures are display-only: nothing
   is written back to the sheet or the JSON feeds, and settled picks
   are never touched. Any fetch failure, format change or unmatched
   team/match simply leaves the existing 「待開賽」 display in place. */
(function (root) {
  "use strict";

  var LEAGUES = [
    "eng.1", "eng.2", "esp.1", "esp.2", "ger.1", "ger.2",
    "ita.1", "ita.2", "fra.1", "fra.2", "ned.1", "por.1",
    "uefa.champions", "uefa.europa", "uefa.europa.conf", "uefa.nations"
  ];
  var POLL_MS = 45000;
  var KICKOFF_TOLERANCE_MS = 2 * 60 * 60 * 1000;

  /* Chinese team name (as written in the sheet) -> ESPN display names.
     Several variants are listed where ESPN naming varies by competition.
     Matching is accent/punctuation-insensitive. A team missing here
     simply never matches, so its card keeps 「待開賽」. */
  var TEAM_MAP = {
    "AC米蘭": ["AC Milan"],
    "PSV燕豪芬": ["PSV Eindhoven", "PSV"],
    "RB萊比錫": ["RB Leipzig"],
    "丹麥": ["Denmark"],
    "侯城": ["Hull City"],
    "冰島": ["Iceland"],
    "切爾達": ["Celta Vigo", "RC Celta de Vigo"],
    "列斯聯": ["Leeds United"],
    "利物浦": ["Liverpool"],
    "利雲特": ["Levante", "Levante UD"],
    "博德閃耀": ["Bodo/Glimt", "Bodø/Glimt", "FK Bodo/Glimt"],
    "博洛尼亞": ["Bologna"],
    "卡利亞里": ["Cagliari"],
    "史浩克04": ["Schalke 04", "FC Schalke 04"],
    "史特加": ["VfB Stuttgart", "Stuttgart"],
    "國際米蘭": ["Internazionale", "Inter Milan", "Inter"],
    "塞爾維亞": ["Serbia"],
    "士砵亭": ["Sporting CP", "Sporting Lisbon"],
    "多蒙特": ["Borussia Dortmund"],
    "奧摩尼亞": ["Omonia Nicosia", "AC Omonia"],
    "奧格斯堡": ["FC Augsburg", "Augsburg"],
    "奧沙辛拿": ["Osasuna", "CA Osasuna"],
    "威尼斯": ["Venezia"],
    "富咸": ["Fulham"],
    "寧斯": ["LASK Linz", "LASK"],
    "尼斯": ["Nice", "OGC Nice"],
    "巴塞隆拿": ["Barcelona", "FC Barcelona"],
    "巴黎FC": ["Paris FC"],
    "巴黎聖日耳門": ["Paris Saint-Germain", "PSG"],
    "布拉格斯拉維亞": ["Slavia Prague", "SK Slavia Prague"],
    "布魯日": ["Club Brugge", "Club Brugge KV"],
    "希臘": ["Greece"],
    "弗賴堡": ["SC Freiburg", "Freiburg"],
    "德國": ["Germany"],
    "愛華頓": ["Everton"],
    "慕遜加柏": ["Borussia Monchengladbach", "Borussia Mönchengladbach"],
    "拉科魯尼亞": ["Deportivo La Coruna", "Deportivo", "RC Deportivo La Coruña"],
    "拜仁慕尼黑": ["Bayern Munich", "FC Bayern Munich"],
    "拿坡里": ["Napoli", "SSC Napoli"],
    "拿玻里": ["Napoli", "SSC Napoli"],
    "挪威": ["Norway"],
    "摩納哥": ["Monaco", "AS Monaco"],
    "斯洛雲": ["Slovan Bratislava", "SK Slovan Bratislava"],
    "施洛雲": ["Slovan Bratislava", "SK Slovan Bratislava"],
    "新特蘭": ["Sunderland"],
    "曼城": ["Manchester City"],
    "曼聯": ["Manchester United"],
    "朗斯": ["Lens", "RC Lens"],
    "柏林聯": ["Union Berlin", "1. FC Union Berlin"],
    "柏辛域陀尼亞": ["Viktoria Plzen", "FC Viktoria Plzeň", "Viktoria Plzeň"],
    "桑坦德": ["Racing Santander", "Real Racing Club"],
    "歐塞爾": ["Auxerre", "AJ Auxerre"],
    "比斯特": ["Brest", "Stade Brestois"],
    "水晶宮": ["Crystal Palace"],
    "法蘭克福": ["Eintracht Frankfurt"],
    "波圖": ["Porto", "FC Porto"],
    "波蘭": ["Poland"],
    "漢堡": ["Hamburger SV", "Hamburg"],
    "熱刺": ["Tottenham Hotspur"],
    "特魯瓦": ["Troyes", "ESTAC Troyes"],
    "瑞典": ["Sweden"],
    "白禮頓": ["Brighton & Hove Albion", "Brighton"],
    "皇家蘇斯達": ["Real Sociedad"],
    "皇家貝迪斯": ["Real Betis"],
    "皇家馬德里": ["Real Madrid"],
    "盧森堡": ["Luxembourg"],
    "祖雲達斯": ["Juventus"],
    "科木": ["Como", "Como 1907"],
    "科隆": ["FC Cologne", "1. FC Koln", "1. FC Köln", "Cologne"],
    "積基朗尼亞": ["Jagiellonia Bialystok", "Jagiellonia Białystok"],
    "紐卡素": ["Newcastle United"],
    "維拉利爾": ["Villarreal", "Villarreal CF"],
    "緬恩斯": ["Mainz", "1. FSV Mainz 05", "FSV Mainz 05"],
    "羅連安特": ["Lorient", "FC Lorient"],
    "羅馬": ["AS Roma", "Roma"],
    "般尼茅夫": ["AFC Bournemouth", "Bournemouth"],
    "艾拉維斯": ["Alaves", "Deportivo Alavés", "Alavés"],
    "艾華斯堡": ["Elversberg", "SV Elversberg"],
    "荷蘭": ["Netherlands"],
    "萊切": ["Lecce", "US Lecce"],
    "葉士域治": ["Ipswich Town"],
    "薩克達": ["Shakhtar Donetsk"],
    "西維爾": ["Sevilla", "Sevilla FC"],
    "諾定咸森林": ["Nottingham Forest"],
    "費倫天拿": ["Fiorentina", "ACF Fiorentina"],
    "賓福特": ["Brentford"],
    "車路士": ["Chelsea"],
    "里爾": ["Lille", "LOSC Lille"],
    "阿仙奴": ["Arsenal"],
    "阿士東維拉": ["Aston Villa"],
    "阿特蘭大": ["Atalanta"],
    "飛燕諾": ["Feyenoord", "Feyenoord Rotterdam"],
    "馬拉加": ["Malaga", "Málaga CF", "Malaga CF"],
    "馬賽": ["Marseille", "Olympique Marseille"],
    "高雲地利": ["Coventry City"]
  };

  function normName(s) {
    return String(s == null ? "" : s)
      .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
      .toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  }

  var NAME_LOOKUP = {};
  Object.keys(TEAM_MAP).forEach(function (zh) {
    NAME_LOOKUP[zh] = TEAM_MAP[zh].map(normName);
  });

  function teamMatches(zhName, espnTeam) {
    var variants = NAME_LOOKUP[zhName];
    if (!variants || !espnTeam) return false;
    var names = [espnTeam.displayName, espnTeam.name, espnTeam.shortDisplayName]
      .filter(Boolean).map(normName);
    return variants.some(function (v) { return names.indexOf(v) >= 0; });
  }

  /* ---------- provisional return calculation ---------- */

  function parseLineParts(text) {
    /* "−0.5/-1", "+1/+1.5", "3/3.5", "2.5" -> [numbers] or null */
    var t = String(text == null ? "" : text).replace(/−/g, "-").trim();
    var m = t.match(/^[+-]?\d+(?:\.\d+)?(?:\s*\/\s*[+-]?\d+(?:\.\d+)?)?$/);
    if (!m) return null;
    var parts = t.split("/").map(function (p) { return Number(p.trim()); });
    if (parts.some(function (n) { return !isFinite(n); })) return null;
    /* Second part of a quarter line often drops the sign: "-0.5/-1" keeps
       it, "3/3.5" has none, "-1.5/2" would mean -1.5/-2. If signs differ
       and the first is negative, inherit it. */
    if (parts.length === 2 && parts[0] < 0 && parts[1] > 0) parts[1] = -parts[1];
    if (parts.length === 2 && parts[0] > 0 && parts[1] < 0) return null;
    return parts;
  }

  function extractLine(bet) {
    /* Prefer the handicap field; fall back to a number inside pick
       (e.g. pick "巴黎FC +1.5", handicap "+1.5" normally present). */
    var fromHandicap = parseLineParts(String(bet.line || "").replace(/[大小細球]/g, "").trim());
    if (fromHandicap) return fromHandicap;
    var m = String(bet.pick || "").match(/([+-]?\d+(?:\.\d+)?(?:\s*\/\s*[+-]?\d+(?:\.\d+)?)?)\s*(?:大|細|Over|Under)?\s*$/i);
    if (m) return parseLineParts(m[1]);
    return null;
  }

  function outcomeLabel(units) {
    /* units: array of per-half outcomes in {-1, 0, 1} */
    var sum = units.reduce(function (a, b) { return a + b; }, 0);
    if (sum === units.length) return "贏";
    if (sum === -units.length) return "輸";
    if (sum === 0) return "走盤";
    return sum > 0 ? "贏半" : "輸半";
  }

  function settleParts(parts, margin, odds, stake) {
    /* margin: (picked side goals + line) - opponent goals, per part.
       parts are the line values; returns {label, profit}. */
    var perStake = stake / parts.length;
    var outcomes = [], profit = 0;
    parts.forEach(function (line) {
      var adj = margin + line;
      if (adj > 0) { outcomes.push(1); profit += perStake * (odds - 1); }
      else if (adj < 0) { outcomes.push(-1); profit -= perStake; }
      else outcomes.push(0);
    });
    return { label: outcomeLabel(outcomes), profit: profit };
  }

  /* bet: mapped bet {home, away, pick, line, market, odds, stake}.
     Returns {label, profit} or null when the side/line is ambiguous. */
  function provisional(bet, homeScore, awayScore) {
    var pick = String(bet.pick || "");
    var lineText = String(bet.line || "");
    var odds = Number(bet.odds), stake = Number(bet.stake);
    if (!(odds > 1) || !(stake > 0)) return null;
    if (pick.indexOf("投降") >= 0) return null;

    var combined = pick + " " + lineText;
    var isUnder = /細|Under/i.test(combined) && !/大(?![小])/.test(pick.replace(/大小球/g, ""));
    var isOver = (/大/.test(pick.replace(/大小球/g, "")) || /Over/i.test(combined)) && !isUnder;
    /* "3.5 球 細 (Over 3.5 No)" is an under bet despite containing Over. */
    if (/Over\s*[\d.]+\s*No/i.test(combined)) { isUnder = true; isOver = false; }
    if (String(bet.market || "") === "over_under" && !isOver && !isUnder) return null;

    if (isOver || isUnder) {
      var ouParts = extractLine(bet);
      if (!ouParts) return null;
      var total = homeScore + awayScore;
      /* For over: margin = total - line. For under: line - total.
         settleParts adds the line, so pass margin accordingly. */
      var res = isOver
        ? settleParts(ouParts.map(function (l) { return -l; }), total, odds, stake)
        : settleParts(ouParts, -total, odds, stake);
      return res;
    }

    /* Moneyline / HAD: picked team must win outright. */
    if (/Moneyline|HAD|主勝|客勝/i.test(combined)) {
      var side = pickSide(bet);
      if (!side) {
        if (/主勝/.test(combined)) side = "home";
        else if (/客勝/.test(combined)) side = "away";
      }
      if (!side) return null;
      var won = side === "home" ? homeScore > awayScore : awayScore > homeScore;
      return won
        ? { label: "贏", profit: stake * (odds - 1) }
        : { label: "輸", profit: -stake };
    }

    /* Asian handicap. */
    var ahSide = pickSide(bet);
    if (!ahSide) return null;
    var parts = extractLine(bet);
    if (!parts) return null;
    var margin = ahSide === "home" ? homeScore - awayScore : awayScore - homeScore;
    return settleParts(parts, margin, odds, stake);
  }

  function pickSide(bet) {
    var pick = String(bet.pick || "");
    var home = String(bet.home || ""), away = String(bet.away || "");
    if (/讓球\s*主/.test(pick)) return "home";
    if (/讓球\s*客/.test(pick)) return "away";
    var homeIn = home && pick.indexOf(home) >= 0;
    var awayIn = away && pick.indexOf(away) >= 0;
    if (homeIn && !awayIn) return "home";
    if (awayIn && !homeIn) return "away";
    return null;
  }

  /* ---------- fetching + matching ---------- */

  var liveByKey = {};   /* betKey -> {state, clock, homeScore, awayScore, label, profit} */
  var getBets = null, onUpdate = null, timer = null, started = false;

  function betKey(b) {
    return [b.date, b.time, b.home, b.away, b.pick].join("|");
  }

  function kickoffUtcMs(b) {
    /* date + kickoff_hkt are Hong Kong time (UTC+8, no DST). */
    var m = String(b.time || "").match(/^(\d{1,2}):(\d{2})/);
    if (!b.date || !m) return null;
    var ms = Date.parse(b.date + "T00:00:00Z");
    if (!isFinite(ms)) return null;
    return ms + (Number(m[1]) * 60 + Number(m[2]) - 8 * 60) * 60000;
  }

  function espnDateParam(utcMs) {
    var d = new Date(utcMs);
    var mm = String(d.getUTCMonth() + 1).padStart(2, "0");
    var dd = String(d.getUTCDate()).padStart(2, "0");
    return d.getUTCFullYear() + mm + dd;
  }

  function fetchScoreboard(league, dateParam) {
    var url = "https://site.api.espn.com/apis/site/v2/sports/soccer/" +
      league + "/scoreboard?dates=" + dateParam;
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then(function (d) {
      return (d && Array.isArray(d.events)) ? d.events : [];
    }, function () { return []; });
  }

  function matchEvent(bet, events) {
    var kick = kickoffUtcMs(bet);
    if (kick == null) return null;
    for (var i = 0; i < events.length; i++) {
      var e = events[i];
      var comp = e && e.competitions && e.competitions[0];
      if (!comp || !Array.isArray(comp.competitors)) continue;
      var startMs = Date.parse(e.date || "");
      if (!isFinite(startMs) || Math.abs(startMs - kick) > KICKOFF_TOLERANCE_MS) continue;
      var home = null, away = null;
      comp.competitors.forEach(function (c) {
        if (c.homeAway === "home") home = c;
        else if (c.homeAway === "away") away = c;
      });
      if (!home || !away) continue;
      if (!teamMatches(bet.home, home.team) || !teamMatches(bet.away, away.team)) continue;
      return { event: e, home: home, away: away };
    }
    return null;
  }

  function refresh(force) {
    if (!getBets || (document.hidden && !force)) return Promise.resolve();
    var pending = getBets().filter(function (b) {
      return b.status === "pending" && b.pick.indexOf("觀望") !== 0;
    });
    if (!pending.length) return Promise.resolve();

    /* Only query dates that pending kickoffs fall on (UTC date of the
       kickoff instant; HKT early-morning games are the previous UTC day). */
    var dates = {};
    pending.forEach(function (b) {
      var kick = kickoffUtcMs(b);
      if (kick != null) dates[espnDateParam(kick)] = true;
    });
    var jobs = [];
    Object.keys(dates).forEach(function (dp) {
      LEAGUES.forEach(function (lg) { jobs.push(fetchScoreboard(lg, dp)); });
    });

    return Promise.all(jobs).then(function (lists) {
      var events = [];
      lists.forEach(function (l) { events = events.concat(l); });
      var changed = false;
      pending.forEach(function (b) {
        var m = matchEvent(b, events);
        var key = betKey(b);
        if (!m) {
          if (liveByKey[key]) { delete liveByKey[key]; changed = true; }
          return;
        }
        var status = (m.event.status && m.event.status.type) || {};
        var state = status.state; /* pre | in | post */
        if (state !== "in" && state !== "post") {
          if (liveByKey[key]) { delete liveByKey[key]; changed = true; }
          return;
        }
        /* Extra time / penalties are not the 90-minute market basis. */
        if (/EXTRA|PENALT|SHOOTOUT/i.test(String(status.name || ""))) return;
        var hs = Number(m.home.score), as = Number(m.away.score);
        if (!isFinite(hs) || !isFinite(as)) return;
        var prov = provisional(b, hs, as);
        var info = {
          state: state,
          clock: state === "in" ? String(m.event.status.displayClock || "") : "",
          homeScore: hs, awayScore: as,
          label: prov ? prov.label : null,
          profit: prov ? prov.profit : null
        };
        var prev = liveByKey[key];
        if (!prev || JSON.stringify(prev) !== JSON.stringify(info)) {
          liveByKey[key] = info;
          changed = true;
        }
      });
      if (changed && onUpdate) onUpdate();
    }, function () { /* keep existing display on any failure */ });
  }

  function start(betsFn, updateFn) {
    getBets = betsFn;
    onUpdate = updateFn;
    if (started) { refresh(true); return; }
    started = true;
    refresh(true);
    timer = setInterval(function () { refresh(false); }, POLL_MS);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) refresh(true);
    });
  }

  function infoFor(bet) {
    if (!bet || bet.status !== "pending") return null;
    return liveByKey[betKey(bet)] || null;
  }

  root.LiveScores = {
    start: start,
    infoFor: infoFor,
    provisional: provisional,
    _teamMap: TEAM_MAP
  };
})(typeof window !== "undefined" ? window : globalThis);
