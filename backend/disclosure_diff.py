# backend/disclosure_diff.py
"""
Historical disclosure comparison: what a company changed in its Risk
Factors (or MD&A) between two filings, with the exact passages from both.

Method (deterministic, no language model):
1. Split each section into paragraphs. Short lines are risk-factor headings
   and are attached to the paragraphs beneath them; page furniture is dropped.
2. Normalise for comparison: lower-case, numbers / dates / dollar amounts
   masked, punctuation and whitespace collapsed. Two paragraphs equal after
   normalisation but not before differ only in figures or dates: a
   "routine update", shown separately from real edits.
3. Pair the remaining paragraphs one-to-one by TF-IDF cosine similarity
   (greedy, highest first, threshold MATCH_THRESHOLD). Paired but not
   identical = "modified"; unpaired in the newer filing = "new"; unpaired in
   the older one = "removed".
4. For modified paragraphs, a word-level diff marks what was inserted and
   deleted, and the share of words changed.
5. Tag each change with categories (liquidity, debt, customer concentration,
   litigation, regulatory, accounting, cybersecurity, ...) by keyword, and
   rank by a transparent materiality score.

Limits: a paragraph that is split, merged or heavily reworded can show as
"removed" + "new" rather than "modified"; categories are keyword-based;
materiality is a ranking aid, not a prediction (see EVALUATION_REPORT.md).
"""

import difflib
import re
from typing import Dict, List, Optional, Tuple

from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402
from sklearn.metrics.pairwise import cosine_similarity

DIFF_VERSION = "v4"
MATCH_THRESHOLD = 0.5
MIN_PARAGRAPH_CHARS = 120
HEADING_MAX_CHARS = 300

_FURNITURE = re.compile(
    r"^\s*(?:\d{1,3}|[ivxl]{1,6}|page\s+\d+|table\s+of\s+contents|part\s+[iv]+(?:\s*[,.]?\s*item\s+\d{1,2}[a-c]?\.?)?"
    r"|item\s+1a\.?\s*risk\s+factors\.?|risk\s+factors)\s*$",
    re.IGNORECASE)
_NUMBERISH = re.compile(
    r"\$?\s?\d[\d,]*(?:\.\d+)?\s*(?:%|percent|billion|million|thousand)?|\b(?:january|february|march|april|may|june|"
    r"july|august|september|october|november|december)\b|\bfiscal\s+\d{4}\b|\b(?:19|20)\d{2}\b",
    re.IGNORECASE)

CATEGORIES: Dict[str, str] = {
    "Liquidity": r"\bliquidity|cash\s+flows?\s+(?:from\s+operations\s+)?(?:may\s+be\s+)?insufficient|working\s+capital|"
                 r"access\s+to\s+(?:capital|financing)",
    "Debt and refinancing": r"\bindebtedness|\bdebt\b|refinanc|credit\s+(?:facility|agreement|rating)|covenant|"
                            r"maturit(?:y|ies)|notes\s+due|interest\s+expense",
    "Customer concentration": r"(?:significant|largest|limited\s+number\s+of|small\s+number\s+of|key)\s+customers?|"
                              r"customer\s+concentration|\d+%\s+of\s+(?:our\s+)?(?:total\s+)?(?:net\s+)?revenue",
    "Supplier and supply chain": r"supplier|supply\s+chain|single[\s-]source|sole[\s-]source|shortage|lead\s+times?|"
                                 r"manufactur\w+\s+capacity|component",
    "Litigation": r"litigation|lawsuit|class\s+action|legal\s+proceedings?|settlement|plaintiff|indemnif",
    "Regulatory": r"regulat\w+|government\s+(?:investigation|inquiry)|antitrust|competition\s+law|"
                  r"federal\s+trade\s+commission|\bsec\b|compliance|export\s+control|sanction|license",
    "Accounting and controls": r"material\s+weakness|internal\s+control|restat\w+|impairment|"
                               r"critical\s+accounting|goodwill|write[\s-]?(?:down|off)",
    "Going concern": r"going\s+concern|substantial\s+doubt|bankruptcy|insolven",
    "Cybersecurity": r"cyber|data\s+breach|security\s+incident|ransomware|unauthori[sz]ed\s+access|hack",
    "AI": r"artificial\s+intelligence|\bai\b|machine\s+learning|generative|large\s+language\s+model",
    "Geopolitics and trade": r"tariff|trade\s+(?:war|polic|restriction)|geopolitic|china|taiwan|russia|ukraine|"
                             r"middle\s+east|israel|war\b|conflict",
    "Macroeconomic": r"inflation|interest\s+rates?|recession|economic\s+(?:downturn|conditions|uncertainty)|"
                     r"foreign\s+(?:currency|exchange)",
    "Competition": r"competit\w+|market\s+share|new\s+entrants?|pricing\s+pressure",
    "People": r"key\s+personnel|talent|attract\s+and\s+retain|labor\s+(?:shortage|cost|union)|executive\s+officers?",
    "Climate and environment": r"climate|environmental|emissions|greenhouse|sustainab",
}
_CATEGORY_RES = {k: re.compile(v, re.IGNORECASE) for k, v in CATEGORIES.items()}
# Categories that matter most for financial health rank higher.
HEALTH_CATEGORIES = {"Liquidity", "Debt and refinancing", "Going concern", "Accounting and controls",
                     "Customer concentration"}


# =============================================================================
# Paragraphs
# =============================================================================

def split_paragraphs(section_text: str) -> List[Dict]:
    """
    Pure function. [{'heading', 'text'}] in document order. Lines shorter
    than MIN_PARAGRAPH_CHARS are treated as headings (risk-factor titles)
    and attached to the paragraphs that follow them.
    """
    paragraphs: List[Dict] = []
    heading = ""
    lines = [re.sub(r"\s+", " ", raw).strip() for raw in section_text.split("\n")]
    lines = [ln for ln in lines if ln and not _FURNITURE.match(ln) and not _FOOTER.search(ln)]
    # Rejoin text cut by a page break before anything else: a fragment with no
    # closing punctuation would otherwise look like a heading and be dropped.
    joined: List[str] = []
    for ln in lines:
        if joined and ln[:1].islower() and not re.search(r"[.!?:;”\")]\s*$", joined[-1]) \
                and not _BULLET.match(ln):
            joined[-1] += " " + ln
        else:
            joined.append(ln)
    lines = joined
    for k, line in enumerate(lines):
        prev = paragraphs[-1] if paragraphs else None
        nxt = lines[k + 1] if k + 1 < len(lines) else ""
        # Titles written as one full sentence ("Commercial arrangements expose
        # us to counterparty risks.") followed by a longer body paragraph.
        if (len(line) <= 250 and line[:1].isupper() and not _BULLET.match(line)
                and len(re.findall(r"[.!?](?:\s|$)", line)) == 1 and len(nxt) > 1.5 * len(line)
                and (not prev or re.search(r"[.!?:;”\")]\s*$", prev["text"]))):
            heading = line
            continue
        # List items ("•exposure to...") belong to the paragraph they follow.
        if _BULLET.match(line):
            if prev:
                prev["text"] += " " + line
                prev["ends_with_list"] = True
            continue
        # A page break can split a paragraph: the continuation starts in
        # lower case, or the previous part didn't end a sentence. After a
        # list, only a lower-case line continues it: list items often end
        # without a full stop ("...; and"), and the next paragraph is new.
        after_list = bool(prev and prev.get("ends_with_list"))
        if prev and len(line) >= 40 and not _looks_like_heading(line) and (
                line[:1].islower()
                or (not after_list and not re.search(r"[.!?:;”\")]\s*$", prev["text"]))):
            prev["text"] += " " + line
            continue
        if len(line) < MIN_PARAGRAPH_CHARS or _looks_like_heading(line):
            heading = line
            continue
        paragraphs.append({"heading": heading, "text": line})
    for p in paragraphs:
        p.pop("ends_with_list", None)
    return paragraphs


_BULLET = re.compile(r"^\s*(?:[•●▪◦\-–—]|\(\w\)|\d{1,2}[.)])\s*")
_FOOTER = re.compile(r"^\d{1,3}\s*\|.*\b(?:10-K|10-Q|annual report)\b|^.*\b(?:10-K|10-Q)\s*\|\s*\d{1,3}$", re.IGNORECASE)


def _looks_like_heading(line: str) -> bool:
    """Risk-factor titles: capitalised, no sentence-ending punctuation, not too long."""
    return (len(line) <= HEADING_MAX_CHARS and line[:1].isupper()
            and not re.search(r"[.;:,]\s*$", line) and not _BULLET.match(line))


def normalize(text: str) -> str:
    """Pure function. Text with figures and dates masked, for comparison."""
    t = _NUMBERISH.sub(" # ", text.lower())
    t = re.sub(r"[^a-z# ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def categories_for(text: str) -> List[str]:
    return [k for k, rx in _CATEGORY_RES.items() if rx.search(text)]


# =============================================================================
# Matching and word-level diff
# =============================================================================

def word_diff(old: str, new: str) -> Dict:
    """
    Pure function. Segments [{'op': 'equal'|'insert'|'delete', 'text'}] and the
    share of words changed. Figures-only changes are reported as such.
    """
    a, b = old.split(), new.split()
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    segments, changed = [], 0
    inserted, deleted = [], []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            segments.append({"op": "equal", "text": " ".join(a[i1:i2])})
            continue
        if i2 > i1:
            segments.append({"op": "delete", "text": " ".join(a[i1:i2])})
            deleted.extend(a[i1:i2])
        if j2 > j1:
            segments.append({"op": "insert", "text": " ".join(b[j1:j2])})
            inserted.extend(b[j1:j2])
        changed += max(i2 - i1, j2 - j1)
    total = max(len(a), len(b)) or 1
    return {"segments": segments, "changed_share": round(changed / total, 3),
            "inserted_text": " ".join(inserted), "deleted_text": " ".join(deleted)}


def match_paragraphs(old: List[str], new: List[str], threshold: float = MATCH_THRESHOLD) -> List[Tuple[int, int, float]]:
    """
    Pure function. One-to-one pairs (old_index, new_index, similarity),
    greedy by similarity. Exact normalised matches pair first.
    """
    if not old or not new:
        return []
    pairs: List[Tuple[int, int, float]] = []
    used_old, used_new = set(), set()
    norm_old = [normalize(t) for t in old]
    norm_new = [normalize(t) for t in new]
    index: Dict[str, List[int]] = {}
    for i, n in enumerate(norm_old):
        index.setdefault(n, []).append(i)
    for j, n in enumerate(norm_new):
        for i in index.get(n, []):
            if i not in used_old:
                pairs.append((i, j, 1.0))
                used_old.add(i)
                used_new.add(j)
                break
    rest_old = [i for i in range(len(old)) if i not in used_old]
    rest_new = [j for j in range(len(new)) if j not in used_new]
    if rest_old and rest_new:
        vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1)
        vec.fit([norm_old[i] for i in rest_old] + [norm_new[j] for j in rest_new])
        sim = cosine_similarity(vec.transform([norm_old[i] for i in rest_old]),
                                vec.transform([norm_new[j] for j in rest_new]))
        # TF-IDF misses a partly rewritten paragraph that keeps most of its
        # wording in order, so also measure in-order word overlap and keep the
        # higher of the two. Only for pairs with some vocabulary in common.
        candidates = []
        for a in range(len(rest_old)):
            words_a = norm_old[rest_old[a]].split()
            for b in range(len(rest_new)):
                score = float(sim[a][b])
                if score < threshold and score >= 0.15:
                    sm = difflib.SequenceMatcher(None, words_a, norm_new[rest_new[b]].split(), autojunk=False)
                    score = max(score, sm.ratio())
                if score >= threshold:
                    candidates.append((score, rest_old[a], rest_new[b]))
        candidates.sort(reverse=True)
        for s, i, j in candidates:
            if i in used_old or j in used_new:
                continue
            pairs.append((i, j, round(float(s), 3)))
            used_old.add(i)
            used_new.add(j)
    return sorted(pairs, key=lambda p: p[1])


# =============================================================================
# Comparison
# =============================================================================

def _materiality(kind: str, cats: List[str], changed_share: float, length: int) -> float:
    base = {"new": 3.0, "removed": 2.0, "modified": 1.0 + 2 * changed_share, "routine": 0.1}[kind]
    if HEALTH_CATEGORIES & set(cats):
        base += 1.0
    return round(base + min(length, 3000) / 3000, 3)


def compare_texts(old_text: str, new_text: str) -> Dict:
    """
    Pure function. Changes between two versions of a section, most material
    first, plus counts.
    """
    old_p, new_p = split_paragraphs(old_text), split_paragraphs(new_text)
    pairs = match_paragraphs([p["text"] for p in old_p], [p["text"] for p in new_p])
    matched_old = {i for i, _, _ in pairs}
    matched_new = {j for _, j, _ in pairs}
    changes: List[Dict] = []
    unchanged = 0

    for i, j, sim in pairs:
        a, b = old_p[i]["text"], new_p[j]["text"]
        if a == b:
            unchanged += 1
            continue
        if normalize(a) == normalize(b):
            kind = "routine"
        else:
            kind = "modified"
        d = word_diff(a, b)
        if kind == "modified" and d["changed_share"] < 0.02:
            unchanged += 1  # punctuation or a single word: not worth a reader's time
            continue
        cats = categories_for(d["inserted_text"] + " " + d["deleted_text"]) or categories_for(b)
        changes.append({"kind": kind, "heading": new_p[j]["heading"] or old_p[i]["heading"],
                        "old": a, "new": b, "similarity": sim, "changed_share": d["changed_share"],
                        "segments": d["segments"], "categories": cats,
                        "materiality": _materiality(kind, cats, d["changed_share"], len(b))})
    for j, p in enumerate(new_p):
        if j not in matched_new:
            cats = categories_for(p["text"])
            changes.append({"kind": "new", "heading": p["heading"], "old": None, "new": p["text"],
                            "categories": cats, "materiality": _materiality("new", cats, 1.0, len(p["text"]))})
    for i, p in enumerate(old_p):
        if i not in matched_old:
            cats = categories_for(p["text"])
            changes.append({"kind": "removed", "heading": p["heading"], "old": p["text"], "new": None,
                            "categories": cats, "materiality": _materiality("removed", cats, 1.0, len(p["text"]))})
    changes.sort(key=lambda c: -c["materiality"])
    counts = {k: sum(1 for c in changes if c["kind"] == k) for k in ("new", "removed", "modified", "routine")}
    counts["unchanged"] = unchanged
    by_category: Dict[str, Dict[str, int]] = {}
    for c in changes:
        if c["kind"] == "routine":
            continue
        for cat in c["categories"]:
            by_category.setdefault(cat, {"new": 0, "removed": 0, "modified": 0})[c["kind"]] += 1
    return {"paragraphs_old": len(old_p), "paragraphs_new": len(new_p), "counts": counts,
            "by_category": by_category, "changes": changes}


# =============================================================================
# Filings: pick a company's 10-K/10-Q pair and compare a section
# =============================================================================

SECTIONS = {"risk_factors": {"10-K": "risk_factors", "10-Q": "item_1a"},
            "mda": {"10-K": "mda", "10-Q": "item_2"}}


def comparable_filings(cik: str, session, form: str = "10-K", limit: int = 12) -> list:
    from . import point_in_time as pit
    return [{"form": f["form"], "filing_date": f["filing_date"], "report_date": f["report_date"],
             "accession_number": f["accession_number"]}
            for f in pit.all_filings(cik, session) if f["form"] == form][:limit]


def compare_filings(ticker: str, session, section: str = "risk_factors", form: str = "10-K",
                    current: Optional[str] = None, prior: Optional[str] = None) -> Dict:
    """
    Compare `section` between two filings of one company (default: its two
    most recent of `form`). Results are cached per filing pair: filed
    documents never change.
    """
    from universal_section_extractor import extract_all_sections
    from . import db, point_in_time as pit, sec_utils

    if section not in SECTIONS or form not in ("10-K", "10-Q"):
        raise ValueError("unsupported section or form")
    cik = sec_utils.get_cik_for_ticker(ticker, session)
    if not cik:
        raise LookupError(f"No SEC filer found for '{ticker}'")
    filings = [f for f in pit.all_filings(cik, session) if f["form"] == form]
    if current:
        filings_cur = [f for f in filings if f["accession_number"] == current.replace("-", "")]
    else:
        filings_cur = filings[:1]
    if not filings_cur:
        raise LookupError("Filing not found")
    cur = filings_cur[0]
    if prior:
        prev = next((f for f in filings if f["accession_number"] == prior.replace("-", "")), None)
    else:
        prev = next((f for f in filings if f["filing_date"] < cur["filing_date"]), None)
    if not prev:
        raise LookupError("No earlier filing to compare with")

    key = f"{DIFF_VERSION}|{cik}|{prev['accession_number']}|{cur['accession_number']}|{section}"
    cached = db.cache_get("disclosure_diff", key, ttl_seconds=None)
    if cached is not None:
        return cached

    texts = []
    for f in (prev, cur):
        body = sec_utils.fetch_filing_text(cik, f, session) or ""
        texts.append(extract_all_sections(body, max_chars=None).get(SECTIONS[section][form], ""))
    if min(len(t) for t in texts) < 2000:
        raise LookupError(f"Couldn't locate the {section.replace('_', ' ')} section in one of the filings")
    result = compare_texts(texts[0], texts[1])
    result.update({
        "ticker": ticker.upper(), "section": section, "form": form, "version": DIFF_VERSION,
        "prior": {"filing_date": prev["filing_date"], "accession_number": prev["accession_number"],
                  "url": sec_utils.get_filing_document_url(cik, prev)},
        "current": {"filing_date": cur["filing_date"], "accession_number": cur["accession_number"],
                    "url": sec_utils.get_filing_document_url(cik, cur)},
    })
    db.cache_set("disclosure_diff", key, result)
    return result
