// 참여 판단: 공고 요소(facts) × 회사 역량 카드(TOML) → Go / 조건부 Go / No-Go / 검토 필요
// capability/match.py · certs.py · card.py 의 규칙을 그대로 옮긴 것. 파이썬 쪽 규칙을 바꾸면 여기도 함께 바꾼다.
// 같은 결과가 나오는지는 tests_extension/fit_test.js 가 파이썬이 낸 결과(expected.json)와 비교해 확인한다.
// 화면·저장소에 의존하지 않는다(화면 연결은 fit_ui.js).

export const MET = "충족", PARTIAL = "부분", UNMET = "미충족", UNKNOWN = "확인 필요";

// ---------------- TOML 읽기(카드·인증 카탈로그에 쓰는 문법) ----------------
export function parseToml(src) {
  let i = 0;
  src = src.replace(/^﻿/, "").replace(/\r\n/g, "\n");
  const root = {};
  let cur = root;
  const fail = (msg) => { throw new Error(`TOML ${src.slice(0, i).split("\n").length}번째 줄: ${msg}`); };
  const blank = () => { while (src[i] === " " || src[i] === "\t") i++; };
  const comment = () => { if (src[i] === "#") while (i < src.length && src[i] !== "\n") i++; };
  const gap = () => { for (;;) { const p = i; while (/\s/.test(src[i] ?? "")) i++; comment(); if (i === p) return; } };
  const eol = () => { blank(); comment(); if (i < src.length && src[i] !== "\n") fail(`줄 끝에 알 수 없는 글자 '${src[i]}'`); i++; };
  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const put = (o, k, v) => {
    if (own(o, k)) fail(`'${k}' 항목이 두 번 나옴`);
    Object.defineProperty(o, k, { value: v, enumerable: true, writable: true, configurable: true });
  };

  function string() {
    const q = src[i];
    if (src.startsWith(q.repeat(3), i)) {
      const end = src.indexOf(q.repeat(3), i + 3);
      if (end < 0) fail("여러 줄 문자열이 닫히지 않음");
      const body = src.slice(i + 3, end).replace(/^\n/, "");
      if (q === '"' && body.includes("\\")) fail("여러 줄 문자열 안의 \\ 는 지원하지 않음");
      i = end + 3;
      return body;
    }
    let out = "";
    for (i++; ; i++) {
      const c = src[i];
      if (c === undefined || c === "\n") fail("따옴표가 닫히지 않음");
      if (c === q) { i++; return out; }
      if (c !== "\\" || q === "'") { out += c; continue; }
      const e = src[++i];
      const simple = { n: "\n", t: "\t", r: "\r", b: "\b", f: "\f", '"': '"', "\\": "\\" }[e];
      if (simple !== undefined) { out += simple; continue; }
      const hex = src.slice(i + 1, i + 1 + (e === "u" ? 4 : 8));
      if ((e !== "u" && e !== "U") || !/^([0-9a-f]{4}|[0-9a-f]{8})$/i.test(hex)) fail(`알 수 없는 표시 '\\${e}'`);
      out += String.fromCodePoint(parseInt(hex, 16));
      i += hex.length;
    }
  }
  function key() {
    if (src[i] === '"' || src[i] === "'") return string();
    const m = /^[A-Za-z0-9_-]+/.exec(src.slice(i, i + 200));
    if (!m) fail("항목 이름을 읽을 수 없음(한글 이름은 따옴표로 감싸야 함)");
    i += m[0].length;
    return m[0];
  }
  function path() {
    const ks = [];
    for (;;) { blank(); ks.push(key()); blank(); if (src[i] !== ".") return ks; i++; }
  }
  // 마지막 이름 앞까지 내려간다. [[배열]] 은 마지막 항목으로 들어간다.
  function descend(o, ks) {
    for (const k of ks) {
      if (!own(o, k)) put(o, k, {});
      o = Array.isArray(o[k]) ? o[k][o[k].length - 1] : o[k];
      if (!o || typeof o !== "object") fail(`'${k}' 는 표가 아님`);
    }
    return o;
  }
  function pair(o) {
    const ks = path();
    if (src[i] !== "=") fail("'=' 가 없음");
    i++; blank();
    put(descend(o, ks.slice(0, -1)), ks[ks.length - 1], value());
  }
  function value() {
    const c = src[i];
    if (c === '"' || c === "'") return string();
    if (c === "[") {
      const out = [];
      for (i++; ;) {
        gap();
        if (src[i] === "]") { i++; return out; }
        out.push(value());
        gap();
        if (src[i] === ",") i++; else if (src[i] !== "]") fail("목록에 쉼표나 ']' 가 없음");
      }
    }
    if (c === "{") {
      const out = {};
      i++; blank();
      if (src[i] === "}") { i++; return out; }
      for (;;) {
        pair(out); blank();
        if (src[i] === "}") { i++; return out; }
        if (src[i] !== ",") fail("{ } 안에 쉼표나 '}' 가 없음");
        i++; blank();
      }
    }
    const m = /^[^\s,\]}#]+/.exec(src.slice(i, i + 100));
    const t = m ? m[0] : "";
    let v;
    if (t === "true" || t === "false") v = t === "true";
    else if (/^[+-]?\d+(_\d+)*(\.\d+(_\d+)*)?$/.test(t)) v = Number(t.replace(/_/g, ""));
    else fail(t ? `값 '${t}' 를 읽을 수 없음(글자는 따옴표로 감싸야 함)` : "값이 비어 있음");
    i += t.length;
    return v;
  }

  for (;;) {
    gap();
    if (i >= src.length) return root;
    if (src[i] !== "[") { pair(cur); eol(); continue; }
    const many = src[i + 1] === "[";
    i += many ? 2 : 1;
    const ks = path(), last = ks[ks.length - 1];
    if (!src.startsWith(many ? "]]" : "]", i)) fail("대괄호가 닫히지 않음");
    i += many ? 2 : 1;
    const parent = descend(root, ks.slice(0, -1));
    if (many) {
      if (!own(parent, last)) put(parent, last, []);
      if (!Array.isArray(parent[last])) fail(`'${last}' 는 목록이 아님`);
      parent[last].push(cur = {});
    } else {
      if (!own(parent, last)) put(parent, last, {});
      cur = descend(parent, [last]);
    }
    eol();
  }
}

// ---------------- 역량 카드 ----------------
const STATUS = ["보유", "신청중", "추진중", "만료", "확인필요"];
const SIZES = ["소상공인", "소기업", "중소기업", "중견기업", "대기업", ""];

/** TOML 본문 → 카드. 빠진 칸은 비운 채로 채우고, 판정을 틀리게 만들 값은 오류로 알린다. */
export function loadCard(text) {
  const d = parseToml(text);
  if (!d.company?.name) throw new Error("[company] 의 name(회사 이름)이 없습니다.");
  const company = { founded: "", hq_region: "", size: "", ...d.company };
  if (!SIZES.includes(company.size)) throw new Error(`기업 규모 '${company.size}' 는 쓸 수 없는 값입니다(${SIZES.filter(Boolean).join("·")}).`);
  if (company.founded && !parseDate(company.founded)) throw new Error(`설립일 '${company.founded}' 은 YYYY-MM-DD 형식이어야 합니다.`);
  const cred = (c) => {
    const x = { status: "보유", aliases: [], ...c };
    if (!x.name) throw new Error("이름(name)이 없는 면허·인증이 있습니다.");
    if (!STATUS.includes(x.status)) throw new Error(`'${x.name}' 의 상태 '${x.status}' 는 쓸 수 없는 값입니다(${STATUS.join("·")}).`);
    return x;
  };
  const list = (k) => {
    const v = d[k] ?? [];
    if (!Array.isArray(v)) throw new Error(`${k} 는 [[${k}]] 형식의 목록이어야 합니다.`);
    return v;
  };
  const card = {
    company,
    credentials: [...list("licenses"), ...list("certifications")].map(cred),
    people: list("people").map((p) => ({ role: "", expertise: [], credentials: [], ...p })),
    partners: list("partners").map((p) => ({ name: "", covers: [], ...p })),
    production: { mode: "", ...d.production },
    preferences: { focus_domains: [], exclude_keywords: [], ...d.preferences },
    g2b_registered: d.g2b_registered ?? null,
    patents: list("patents").map((p) => ({ title: "", status: "등록", registered: "", ...p })),
    products: list("products").map((p) => ({ stage: "", certs: {}, targets: [], ...p })),
    rd_projects: list("rd_projects").map((r) => ({ title: "", status: "", ended: "", ...r })),
    targets: d.targets || [],
    tracks: list("tracks").map((t) => ({ search: [], title: [], ignore: [], exclude: [], products: [], targets: [], certs: [], ...t })),
  };
  const ks = new Set();
  for (const sec of ["capabilities", "track_records", "patents"]) for (const x of list(sec)) (x.keywords || []).forEach((k) => ks.add(k));
  card.preferences.focus_domains.forEach((k) => ks.add(k));
  for (const [k, alts] of Object.entries(d.synonyms || {})) if (ks.has(k)) alts.forEach((a) => ks.add(a));
  card.keywords = [...ks].filter(Boolean);
  return card;
}

export const loadCatalog = (text) => parseToml(text).cert.map((c) => ({ aliases: [], groups: [], gate: {}, ...c }));

// ---------------- 문자열·날짜 도우미 ----------------
export const n = (s) => (s || "").toLowerCase().replace(/[\s·ㆍ・\-_/()（）[\]]/g, "");
/** 두 표현이 같은 것을 가리키는지(띄어쓰기·기호 무시, 한쪽이 다른 쪽을 포함) */
const hit = (a, b) => { a = n(a); b = n(b); return !!(a && b) && (a.includes(b) || b.includes(a)); };
/** 파트너가 맡을 수 있는 항목인지. 두 글자짜리('연구')는 너무 넓어서 제외 */
const coverHit = (cover, req) => n(cover).length >= 3 && hit(cover, req);
/** 'GR'·'NEP' 같은 영문 약어는 다른 영문 단어 일부로 걸리지 않게 경계를 본다 */
export function inText(name, text) {
  const k = n(name), t = n(text);
  if (k.length < 2) return false;
  if (!/^[\x00-\x7f]*$/.test(k)) return t.includes(k);
  return new RegExp("(?<![a-z])" + k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![a-z])").test(t);
}
const DAY = 86400000;
export function parseDate(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || "");
  if (!m) return null;
  const d = new Date(Date.UTC(+m[1], m[2] - 1, +m[3]));
  return d.toISOString().slice(0, 10) === s ? d : null;
}
/** 오늘 날짜(이 컴퓨터 시각 기준) */
export function today() { const d = new Date(); return new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())); }

const REGIONS = {
  서울특별시: ["서울"], 부산광역시: ["부산"], 대구광역시: ["대구"], 인천광역시: ["인천"], 광주광역시: ["광주"],
  대전광역시: ["대전"], 울산광역시: ["울산"], 세종특별자치시: ["세종"], 경기도: ["경기"], 강원특별자치도: ["강원", "강원도"],
  충청북도: ["충북"], 충청남도: ["충남"], 전북특별자치도: ["전북", "전라북도"], 전라남도: ["전남"], 경상북도: ["경북"],
  경상남도: ["경남"], 제주특별자치도: ["제주"],
};
const ALL_REGIONS = Object.entries(REGIONS).flatMap(([k, v]) => [k, ...v]);
function regionNames(region) {
  for (const [full, shorts] of Object.entries(REGIONS))
    if (hit(region, full) || shorts.some((s) => n(s) === n(region))) return [full, ...shorts];
  return region ? [region] : [];
}

// ---------------- 인증 카탈로그 ----------------
export const certNames = (c) => [c.name, ...c.aliases];
function findCert(cat, text) {
  const t = n(text);
  const same = cat.find((c) => certNames(c).some((x) => n(x) === t));
  if (same) return same;
  let best = null, len = 0;
  for (const c of cat) for (const x of certNames(c)) {
    const k = n(x);
    if (k.length >= 3 && t.includes(k) && k.length > len) { best = c; len = k.length; }
  }
  return best;
}
export const groupsIn = (cat, text) => [...new Set(cat.flatMap((c) => c.groups))].filter((g) => n(text).includes(n(g)));
export const cardCert = (cat, card, cert) =>
  card.credentials.find((cr) => findCert(cat, cr.name) === cert || cr.aliases.some((a) => findCert(cat, a) === cert)) || null;
const isPending = (cr) => cr.status === "신청중" || cr.status === "추진중";
export function groupStatus(cat, card, group) {
  const held = [], pending = [];
  for (const c of cat) {
    if (!c.groups.includes(group)) continue;
    const cr = cardCert(cat, card, c);
    if (cr?.status === "보유") held.push(cr.name);
    else if (cr && isPending(cr)) pending.push(`${cr.name} ${cr.status}`);
  }
  return { held, pending };
}
function gateCheck(cat, card, cert, now) {
  const g = cert.gate;
  if ("min_years" in g && card.company.founded) {
    const y = (now - parseDate(card.company.founded)) / DAY / 365.25;
    return `${g.text} — ${y >= g.min_years ? "충족" : "미충족"}(업력 ${y.toFixed(1)}년)`;
  }
  if ("requires" in g) {
    const dep = cat.find((c) => c.id === g.requires), cr = dep && cardCert(cat, card, dep);
    return `${g.text} — 선행 인증 ${cr?.status === "보유" ? "보유" : "없음"}`;
  }
  return g.text || "";
}

// ---------------- 요건별 판정 ----------------
// blocker: 미충족이면 참여 불가로 이어지는 요건 / fixable: 공동수급 파트너로 채울 수 있는 요건
const check = (item, kind, result, reason, blocker = false, fixable = false) => ({ item, kind, result, reason, blocker, fixable });

// 회사 자체 자격이라 공동수급 파트너로 대신할 수 없다
const QUALS = [
  ["소상공인", /소상공인/, "소상공인확인서"],
  ["소기업", /(?<!중)소기업(?!\s*·?\s*소상공인만)/, "중소기업확인서"],
  ["중소기업", /중소기업(?!\s*창업\s*지원법)|중기업/, "중소기업확인서"],
  ["창업기업", /창업기업|창업\s*\d+\s*년\s*이내|업력\s*\d+\s*년\s*이내/, "창업기업확인서"],
  ["벤처기업", /벤처기업|벤처\s*확인/, "벤처기업확인서"],
  ["여성기업", /여성기업/, "여성기업확인서"],
  ["사회적기업", /사회적기업|사회적경제기업/, "사회적기업 인증"],
  ["장애인기업", /장애인기업/, "장애인기업확인서"],
];
const STARTUP_YEARS = 7;   // 중소기업창업 지원법상 창업기업: 업력 7년 이내

export function businessAge(founded, now) {
  const d = parseDate(founded);
  if (!d) return null;
  const y = (now - d) / DAY / 365.25;
  const until = new Date(Date.UTC(d.getUTCFullYear() + STARTUP_YEARS, d.getUTCMonth(), d.getUTCDate()) - DAY);
  return { years: Math.round(y * 10) / 10, startup_until: until.toISOString().slice(0, 10), is_startup: y <= STARTUP_YEARS };
}

/** 요건 문장에 나오는 기업 자격. 소기업·소상공인이 있으면 더 좁은 쪽만 */
function findQuals(text) {
  let found = QUALS.filter(([, rx]) => rx.test(text || "")).map(([k]) => k);
  if (found.includes("소기업")) found = found.filter((k) => k !== "중소기업" && k !== "소상공인");
  return found;
}

const AGE_RX = /(?:창업|업력|설립|사업\s*개시)[^\d]{0,12}?(?:(\d+)\s*년\s*초과\s*)?(\d+(?:\.\d+)?)\s*년\s*(이내|이하|미만|이상|초과)/;
const GENERIC_ELIG = /국가종합전자조달|나라장터|입찰참가자격\s*등록|부정당|국가계약법|시행령\s*제\s*1[23]조|청렴계약/;
const LOCATED = /소재|주된 영업소|본점/;
// 요건이 아닌 문장(근거 규정 이름 · 제출 절차 안내 · 거의 모든 공고에 있는 상투 문구) → 판정에서 빼고 참고로만 둔다
const REF_ONLY = /^\s*[\d.)\s]*\(?(계약예규|기획재정부|조달청|행정안전부)[^)]*\)?\s*[^,.]{0,30}(요령|기준|규정|지침|고시|법률|시행령|시행규칙)\s*$|(에 따름|에 따른다|을 따름|를 따름|준용|참조|참고)\s*\.?$/;
const PROCEDURE = /사본|원본|제출 시|제출하여야|제출 가능|날인|서식|양식|교체하고자|승인을 받아|변경 시|별첨|첨부/;
const BOILER = /부도|파산|영업정지|결격|불이익|입찰\s*보증금|보증보험|이의가 없음|확약|무효입니다|무효로|등록취소|휴업|폐업|워크아웃|법정관리/;
const isNote = (s) => REF_ONLY.test(s) || PROCEDURE.test(s) || GENERIC_ELIG.test(s) || BOILER.test(s);
const JOINT_OK = /허용|가능|공동수급|공동이행|분담이행|의무/;
const JOINT_NO = /불허|불가|허용하지|허용 안|단독/;

function rules(card, cat, now) {
  function region(limit) {
    if (!limit) return null;
    const hq = card.company.hq_region;
    if (!hq) return check(limit, "지역", UNKNOWN, "카드에 본점 소재지가 없음", true);
    return regionNames(hq).some((x) => n(limit).includes(n(x)))
      ? check(limit, "지역", MET, `본점 소재지 ${hq} 포함`)
      : check(limit, "지역", UNMET, `본점 소재지 ${hq}가 제한 지역에 없음`, true);
  }
  function group(item, g, kind) {
    const { held, pending } = groupStatus(cat, card, g), fixable = g !== "혁신형 중소기업";
    if (held.length) return check(item, kind, MET, `'${g}' 충족 — ${held.join(", ")}`);
    if (pending.length) return check(item, kind, PARTIAL, `'${g}' — ${pending.join(", ")}, 마감 전 발급돼야 함`, true, fixable);
    const members = cat.filter((c) => c.groups.includes(g)).map((c) => c.name).join(", ");
    return check(item, kind, UNMET, `'${g}'(${members}) 중 보유 없음`, true, fixable);
  }
  /** 공고 문장에 숫자로 적힌 업력 조건(예: '업력 3년 초과 7년 이내') */
  function age(item) {
    const m = AGE_RX.exec(item);
    if (!m) return null;
    const a = businessAge(card.company.founded, now);
    if (!a) return check(item, "업력", UNKNOWN, "카드에 설립일 없음", true);
    const lim = Number(m[2]), y = a.years;
    let ok = { 이내: y <= lim, 이하: y <= lim, 미만: y < lim, 이상: y >= lim, 초과: y > lim }[m[3]];
    if (m[1]) ok = ok && y > Number(m[1]);
    return check(item, "업력", ok ? MET : UNMET, `업력 ${y.toFixed(1)}년 (설립 ${card.company.founded})`, true);
  }
  function qual(item, k) {
    const certName = QUALS.find(([x]) => x === k)[2], kind = "기업 자격", size = card.company.size;
    const cr = card.credentials.find((c) => [c.name, ...c.aliases].some((x) => hit(certName, x)));
    if (cr?.status === "보유")
      return k === "소기업" && size === "중소기업"
        ? check(item, kind, UNKNOWN, "중소기업확인서 보유 — 소기업 구분인지 확인", true)
        : check(item, kind, MET, `${cr.name} 보유`);
    if (cr && isPending(cr)) return check(item, kind, PARTIAL, `${cr.name} ${cr.status} — 마감 전 발급돼야 참여 가능`, true);
    // 확인서가 없으면 카드 사실로 해당 가능성만 짚는다(충족으로 치지 않음)
    let fact = "";
    const a = k === "창업기업" ? businessAge(card.company.founded, now) : null;
    if (a && !a.is_startup) return check(item, kind, UNMET, `업력 ${a.years.toFixed(1)}년 — 창업기업(${STARTUP_YEARS}년 이내) 기준 초과`, true);
    if (a) fact = `업력 ${a.years.toFixed(1)}년 — 창업기업 해당(${a.startup_until} 까지), 확인서 필요`;
    else if (["중소기업", "소기업", "소상공인"].includes(k) && size) {
      const ok = ["소상공인", "소기업", "중소기업"].includes(size) && !(k === "소기업" && size === "중소기업") && !(k === "소상공인" && size !== "소상공인");
      fact = `카드 기업 규모 '${size}'` + (ok ? " — 해당 가능, 확인서 보유 확인" : " — 기준과 다를 수 있음");
    }
    if (cr?.status === "확인필요") return check(item, kind, UNKNOWN, `${cr.name} 보유 여부 확인` + (fact ? ` (${fact})` : ""), true);
    if (cr?.status === "만료") return check(item, kind, UNMET, `${cr.name} 만료 — 재발급 필요`, true);
    return check(item, kind, UNKNOWN, fact || `카드에 ${certName} 없음 — 보유 여부 확인`, true);
  }
  function direct(required) {
    if (!required) return null;
    const dp = card.production.direct_production, it = "직접생산확인", kind = "직접생산";
    if (dp === true) return check(it, kind, MET, "직접생산확인 보유");
    if (dp === false) return check(it, kind, UNMET, "직접생산확인 없음", true, true);
    return check(it, kind, UNKNOWN, `카드에 보유 여부 없음 (${card.production.mode || "생산 방식 미기재"})`, true, true);
  }
  function credMatch(req) {
    const c = card.credentials.find((x) => [x.name, ...x.aliases].some((nm) => hit(req, nm)));
    if (c) return c;
    const cert = findCert(cat, req);   // 공고 표현이 카탈로그 별칭일 때(예: '환경마크')
    return cert ? cardCert(cat, card, cert) : null;
  }
  function credential(req, kind) {
    const c = credMatch(req);
    if (!c) {
      const cert = findCert(cat, req), how = cert ? gateCheck(cat, card, cert, now) : "";
      return check(req, kind, UNMET, "카드에 해당 면허·인증 없음" + (how ? ` (${cert.name}: ${how})` : ""), true, true);
    }
    if (c.status === "보유") return check(req, kind, MET, `${c.name} 보유`);
    if (isPending(c)) return check(req, kind, PARTIAL, `${c.name} ${c.status} — 마감 전 발급 여부 확인`, true, true);
    return check(req, kind, UNMET, `${c.name} ${c.status}`, true, true);
  }
  /** 문장형 자격요건. 규칙으로 가를 수 있는 것만 판정, 나머지는 '확인 필요' */
  function eligibility(item) {
    const kind = "자격요건";
    if (GENERIC_ELIG.test(item)) {
      if (card.g2b_registered === false) return check(item, kind, PARTIAL, "나라장터 입찰참가자격 미등록 — 입찰 마감 전 등록하면 해결", true);
      return check(item, kind, MET, card.g2b_registered === null
        ? "일반 입찰참가 요건(나라장터 등록 기업이면 충족 — 카드에 등록 여부 기록 권장)" : "나라장터 입찰참가자격 등록");
    }
    if (/직접생산/.test(item)) return direct(true);
    if (LOCATED.test(item) && ALL_REGIONS.some((x) => n(item).includes(n(x)))) return { ...region(item), kind };
    if (credMatch(item)) return credential(item, kind);
    return check(item, kind, UNKNOWN, "문장형 요건 — 해석 필요", true);
  }
  function person(req) {
    for (const p of card.people) for (const x of [...p.credentials, ...p.expertise])
      if (hit(x, req) || (n(x).length >= 2 && n(req).includes(n(x))))
        return check(req, "인력", PARTIAL, `${p.role}(${x}) 해당 가능 — 경력 연수·참여율 확인`, false, true);
    const p = card.partners.find((q) => q.covers.some((c) => coverHit(c, req)));
    return p ? check(req, "인력", UNMET, `내부 인력 없음, ${p.name}에서 보완 가능`, false, true)
      : check(req, "인력", UNKNOWN, "해당 인력 확인 필요", false, true);
  }
  return { region, group, age, qual, direct, credential, eligibility, person };
}

// ---------------- 분야 적합도 ----------------
function fieldFit(facts, card) {
  const wanted = [...(facts.tech_keywords || []), ...(facts.domains || [])].filter(Boolean);
  const body = [facts.summary, facts.task_scope, (facts.deliverables || []).join(" ")].filter(Boolean).join(" ");
  const matched = wanted.filter((w) => card.keywords.some((o) => hit(w, o)));
  const missing = wanted.filter((w) => !matched.includes(w));
  // 요약·과업에만 나오는 우리 키워드도 근거로 본다. 이미 겹친 것과 같은 말은 뺀다
  let extra = [];
  const seen = matched.map(n);
  for (const o of [...card.keywords].sort((a, b) => b.length - a.length)) {
    const k = n(o);
    if (k.length >= 2 && n(body).includes(k) && !seen.some((x) => x.includes(k) || k.includes(x))) { extra.push(o); seen.push(k); }
  }
  extra = extra.slice(0, 5);
  let score = wanted.length ? matched.length / wanted.length : 0;
  if (extra.length) score = Math.min(1, score + 0.1 * Math.min(extra.length, 3));
  const all = n(body + wanted.join(" "));
  return { fit: Math.round(score * 100) / 100, matched: [...matched, ...extra], missing,
           excluded: card.preferences.exclude_keywords.filter((x) => all.includes(n(x))) };
}

/** 긴 요건 문장을 이유 한 줄에 넣을 수 있게 줄인다 */
function short(item, len = 30) {
  const t = item.replace(/^\s*[\d가-힣]{0,2}[.)]\s*|^[○❍ㅇ①-⑩\-·\s]+/, "").trim();
  return t.length <= len ? t : t.slice(0, len) + "…";
}

/** 맨 위에 둘 세 줄: 결론 / 막힌 것 / 해결 */
function summarize({ verdict, why, checks, partner_needs }) {
  const blocked = checks.filter((c) => c.blocker && (c.result === UNMET || c.result === PARTIAL));
  const asks = checks.filter((c) => c.result === UNKNOWN).length;
  const fixes = blocked.some((c) => c.reason.includes("나라장터")) ? ["마감 전 나라장터 입찰참가자격 등록"] : [];
  const parts = partner_needs.map((x) => [x, x.split(" — ")]);
  for (const [x, p] of parts) if (x.includes(" — 후보: ")) fixes.push(`${p[1].replace("후보: ", "")}와 공동수급(${p[0]})`);
  for (const [x, p] of parts) if (x.includes("탐색 필요")) fixes.push(`${p[0]} 보유 업체 찾기`);
  if (verdict === "No-Go" && !fixes.length) fixes.push("이 공고는 건너뛰기");
  return [`결론: ${verdict} — ${why}`,
    "막힌 것: " + (blocked.length ? [...new Set(blocked.map((c) => short(c.item)))].join(", ") : "없음" + (asks ? ` (확인할 것 ${asks}개)` : "")),
    "해결: " + (fixes.join(" · ") || "바로 준비 가능")];
}

// ---------------- 제목만으로 1차 판정 ----------------
const SERVICE_NOISE = /수집\s*[·ㆍ,및]?\s*운반|운송|위탁\s*처리|처리\s*용역|폐기물\s*처리|음식물|생활폐기물|청소|경비|단가계약|선별|대행|유지\s*보수|소각|감량기|랜더링|하수|감독권한|건설사업관리/;

/** 요건을 아직 뽑지 않은 공고용: 제목·예산만 보고 관심 / 제외 / 보류 (AI 호출 없음) */
export function quickScreen(title, card, budget = null) {
  const t = n(title), pref = card.preferences, noise = SERVICE_NOISE.exec(title || "");
  const ex = pref.exclude_keywords.filter((x) => t.includes(n(x)));
  const keywords = card.keywords.filter((k) => n(k).length >= 2 && t.includes(n(k)));
  if (ex.length || (noise && keywords.length <= 1))
    return { label: "제외", reason: `제외 분야 표현(${ex.length ? ex.join(", ") : noise[0]})`, keywords };
  if (budget && pref.max_budget_krw && budget > pref.max_budget_krw)
    return { label: "보류", reason: `예산 ${budget.toLocaleString("en-US")}원 — 선호 상한 초과`, keywords };
  if (keywords.length) return { label: "관심", reason: "제목에 우리 키워드: " + keywords.slice(0, 4).join(", "), keywords };
  return { label: "보류", reason: "제목만으로는 판단 어려움 — 요소 추출 후 다시 판정", keywords };
}

// ---------------- 종합 ----------------
/** facts 는 서버가 첨부문서에서 뽑은 공고 요소(/api/search 결과의 facts, /api/notice 의 facts) */
export function match(facts, card, cat, now = today()) {
  const R = rules(card, cat, now), checks = [], done = new Set(), notes = [];
  const addQuals = (text, label) => {
    const ks = findQuals(text);
    for (const k of ks) if (!done.has(k)) { done.add(k); checks.push(R.qual(label || text, k)); }
    return ks.length > 0;
  };
  const elig = facts.eligibility || [];

  const region = R.region(facts.region_limit);
  if (region) checks.push(region);
  if (facts.sme_only) {
    // 공고 원문에 소기업·소상공인이 있으면 더 좁은 쪽으로 판정
    const k = findQuals(elig.join(" ")).find((x) => x === "소기업" || x === "소상공인") || "중소기업";
    addQuals(k, `${k} 제한`);
  }
  const direct = R.direct(facts.direct_production);
  if (direct) checks.push(direct);
  for (const lic of facts.licenses || []) {
    const g = groupsIn(cat, lic)[0];
    if (g) checks.push(R.group(lic, g, "면허/인증"));
    else if (!addQuals(lic)) checks.push(R.credential(lic, "면허/인증"));
  }
  for (const e of elig) {
    const a = R.age(e);
    if (a) { checks.push(a); done.add("창업기업"); continue; }   // 숫자로 준 업력 조건이 우선
    const g = groupsIn(cat, e)[0];
    if (g) { checks.push(R.group(e, g, "자격요건")); continue; }
    if (addQuals(e)) continue;
    if (region && LOCATED.test(e)) continue;
    if (direct && e.includes("직접생산")) continue;
    if (isNote(e)) { notes.push(e); continue; }   // 나라장터 등록 여부는 아래에서 한 줄로 따로 판정
    const c = R.eligibility(e);
    if (!checks.some((x) => n(x.item) === n(c.item))) checks.push(c);
  }
  const people = [];
  for (const p of facts.personnel || []) {
    if (PROCEDURE.test(p) && !/자격|경력\s*\d|년 이상|기술사|박사|석사|기사/.test(p)) { notes.push(p); continue; }
    const c = R.person(p);
    if (c.result === UNKNOWN) people.push(p); else checks.push(c);
  }
  // 확인 안 되는 인력 조건은 한 줄로 묶는다(줄마다 물음표가 붙으면 핵심이 묻힘)
  if (people.length) checks.push(check(`투입 인력 조건 ${people.length}건`, "인력", UNKNOWN,
    "공고문에서 자격·경력 확인 필요 — " + people.map((x) => x.slice(0, 40)).join(" / "), false, true));
  if (card.g2b_registered === true && notes.some((x) => GENERIC_ELIG.test(x)) && !checks.some((c) => c.reason.includes("나라장터")))
    checks.unshift(check("나라장터 입찰참가자격 등록", "자격요건", MET, "등록 기업"));
  if (card.g2b_registered === false && !checks.some((c) => c.reason.includes("나라장터")))
    checks.unshift(check("나라장터 입찰참가자격 등록", "자격요건", PARTIAL,
      "미등록 — 나라장터 입찰·전자견적은 등록 업체만 참여, 마감 전 등록하면 해결", true));

  const { fit, matched, missing, excluded } = fieldFit(facts, card);
  const jc = facts.joint_contract;
  let joint = !jc ? null : JOINT_NO.test(jc) ? false : JOINT_OK.test(jc) ? true : null;
  if (/수의/.test(facts.contract_method || "")) {   // 수의계약은 공동수급이 없다
    joint = false;
    checks.forEach((c) => { c.fixable = false; });
  }

  const names = (cs) => cs.map((c) => short(c.item)).join(", ");
  const hard = checks.filter((c) => c.blocker && c.result === UNMET && !c.fixable);
  const fixable = checks.filter((c) => c.blocker && (c.result === UNMET || c.result === PARTIAL) && c.fixable);
  const unknown = checks.filter((c) => c.result === UNKNOWN);
  const waiting = checks.filter((c) => c.blocker && c.result === PARTIAL && !c.fixable);
  const reg = waiting.filter((c) => c.reason.includes("나라장터"));   // 나라장터 미등록: 바로 해결 가능
  const pending = waiting.filter((c) => !reg.includes(c));

  const partner_needs = checks
    .filter((c) => c.fixable && !(c.kind === "인력" && c.result === PARTIAL)
      && (c.result === UNMET || c.result === PARTIAL || (c.result === UNKNOWN && c.blocker)))
    .map((c) => {
      const src = card.partners.filter((p) => p.covers.some((x) => coverHit(x, c.item))).map((p) => p.name);
      return `${c.item} — ` + (src.length ? `후보: ${src.join(", ")}` : "보유 업체 탐색 필요");
    });

  let verdict, why;
  if (hard.length) [verdict, why] = ["No-Go", "공동수급으로도 채울 수 없는 요건 미충족: " + names(hard)];
  else if (excluded.length && fit < 0.3) [verdict, why] = ["No-Go", `제외 분야(${excluded.join(", ")})이고 역량 겹침이 낮음`];
  else if (fit < 0.2 && !matched.length) [verdict, why] = ["No-Go", "공고 분야와 우리 역량의 겹침이 거의 없음"];
  else if (pending.length) [verdict, why] = ["검토 필요", "마감 전에 해결돼야 하는 것: " + pending.map((c) => c.reason.split(" —")[0]).join(", ")];
  else if (fixable.length && joint === false) [verdict, why] = ["No-Go", "부족 요건이 있는데 공동수급 불가: " + names(fixable)];
  else if (fixable.length && joint) [verdict, why] = ["조건부 Go(컨소시엄)", "부족 요건을 공동수급 파트너로 채우면 참여 가능"];
  else if (fixable.length) [verdict, why] = ["검토 필요", "부족 요건 있음, 공동수급 허용 여부가 공고에 없음"];
  else if (unknown.some((c) => c.blocker)) [verdict, why] = ["검토 필요", "참여 자격을 가르는 요건 중 확인 안 된 것: " + names(unknown.filter((c) => c.blocker))];
  else if (fit < 0.3) [verdict, why] = ["검토 필요", "자격은 되지만 분야 겹침이 낮음"];
  else [verdict, why] = ["Go", "필수 요건 충족, 분야 겹침 높음" + (unknown.length ? ` (확인할 것 ${unknown.length}개)` : "")];

  if (reg.length && verdict !== "No-Go") {
    if (verdict === "Go") [verdict, why] = ["Go(등록 후)", "다른 요건은 충족 — 나라장터 입찰참가자격 등록만 하면 참여 가능"];
    else if (verdict.startsWith("조건부")) [verdict, why] = ["조건부 Go(등록 후·컨소시엄)", "나라장터 등록 + 부족 요건을 공동수급 파트너로 채우면 참여 가능"];
    else why += " / 나라장터 입찰참가자격 등록도 필요";
  }

  const to_review = unknown.map((c) => `${c.kind}: ${c.item}`), ev = facts.evaluation || "";
  for (const k of findQuals(ev)) if (!done.has(k)) to_review.push(`평가 가점: ${k} — ${R.qual(k, k).reason}`);
  for (const c of cat) {
    if (c.category === "기업 자격" || !certNames(c).some((x) => inText(x, ev))) continue;
    const cr = cardCert(cat, card, c);
    to_review.push(`평가 가점: ${c.name} — ` + (cr ? `${cr.name} ${cr.status}` : "보유 없음"));
  }
  for (const g of groupsIn(cat, ev)) {
    const { held, pending: wait } = groupStatus(cat, card, g);
    to_review.push(`평가 가점: ${g} — ` + (held.length ? held.join(", ") + " 보유" : wait.join(", ") || "보유 없음"));
  }
  if (ev) to_review.push(`평가 방식: ${ev} — 유사실적·정성평가 근거 매핑`);

  return { verdict, why, fit, matched, missing, excluded, checks, partner_needs, joint, to_review, notes,
           summary: summarize({ verdict, why, checks, partner_needs }) };
}
