# eval_disclosure_diff.py
"""
Accuracy benchmark for backend/disclosure_diff.py.

1. Synthetic perturbation benchmark. For each company, take its real Item 1A
   and build an altered copy with known edits: delete paragraphs, insert
   paragraphs taken from a different company, rewrite paragraphs (replace
   about a third of their sentences with sentences from elsewhere), and
   change only the figures in paragraphs. Compare original -> altered and
   score detection per edit type (recall) and the share of reported changes
   that correspond to a real edit (precision).
2. Real-filing check. For each "new" paragraph the tool reports between two
   real consecutive 10-Ks, look for its closest paragraph in the older
   filing (difflib ratio). A best ratio >= 0.8 means it wasn't really new.

Needs network access to SEC the first time (filings are then cached).
Run: python eval_disclosure_diff.py
"""

import difflib
import json
import random
import re
import sys

try:
    from backend import disclosure_diff as dd
except ImportError:  # during development
    raise
from backend import point_in_time as pit, sec_utils
from universal_section_extractor import extract_all_sections

TICKERS = ["NVDA", "MU", "META", "MSFT", "AAPL", "AMZN", "VST", "CIEN", "PWR", "ETN"]
EDITS_PER_TYPE = 3
SEED = 7


def risk_factors(ticker, session, which=0):
    cik = sec_utils.get_cik_for_ticker(ticker, session)
    ks = [f for f in pit.all_filings(cik, session) if f["form"] == "10-K"]
    f = ks[which]
    text = sec_utils.fetch_filing_text(cik, f, session) or ""
    return extract_all_sections(text, max_chars=None).get("risk_factors", ""), f


def perturb(paragraphs, donor_sentences, rng):
    """Returns (altered paragraph list, ground truth {old_index or new_index: kind})."""
    idx = list(range(len(paragraphs)))
    rng.shuffle(idx)
    chosen = {"removed": idx[:EDITS_PER_TYPE],
              "modified": idx[EDITS_PER_TYPE:2 * EDITS_PER_TYPE],
              "routine": [i for i in idx[2 * EDITS_PER_TYPE:] if re.search(r"\d", paragraphs[i])][:EDITS_PER_TYPE]}
    out, truth_new_text = [], {}
    for i, p in enumerate(paragraphs):
        if i in chosen["removed"]:
            continue
        if i in chosen["modified"]:
            sents = re.split(r"(?<=[.!?])\s+", p)
            k = max(1, len(sents) // 3)
            for s_i in rng.sample(range(len(sents)), k):
                sents[s_i] = rng.choice(donor_sentences)
            p = " ".join(sents)
            truth_new_text[p] = "modified"
        elif i in chosen["routine"]:
            p = re.sub(r"\d+", lambda m: str(int(m.group(0)) + 1), p)
            truth_new_text[p] = "routine"
        out.append(p)
    inserted = rng.sample(donor_sentences, EDITS_PER_TYPE)
    for s in inserted:
        para = s + " " + rng.choice(donor_sentences) + " " + rng.choice(donor_sentences)
        out.insert(rng.randrange(len(out) + 1), para)
        truth_new_text[para] = "new"
    removed_text = {paragraphs[i]: "removed" for i in chosen["removed"]}
    return out, truth_new_text, removed_text


def synthetic(session):
    rng = random.Random(SEED)
    texts = {t: risk_factors(t, session)[0] for t in TICKERS}
    stats = {k: {"tp": 0, "truth": 0} for k in ("new", "removed", "modified", "routine")}
    reported = correct = 0
    for t in TICKERS:
        paras = [p["text"] for p in dd.split_paragraphs(texts[t])]
        donor = [s for other, txt in texts.items() if other != t
                 for p in dd.split_paragraphs(txt) for s in re.split(r"(?<=[.!?])\s+", p["text"]) if len(s) > 80]
        altered, truth_new, truth_removed = perturb(paras, donor, rng)
        result = dd.compare_texts("\n".join(paras), "\n".join(altered))
        for kind in stats:
            stats[kind]["truth"] += sum(1 for v in list(truth_new.values()) + list(truth_removed.values()) if v == kind)
        for c in result["changes"]:
            reported += 1
            key = c["new"] if c["kind"] != "removed" else c["old"]
            expected = truth_new.get(key) if c["kind"] != "removed" else truth_removed.get(key)
            if expected == c["kind"]:
                correct += 1
                stats[c["kind"]]["tp"] += 1
    recall = {k: f"{v['tp']}/{v['truth']} ({v['tp'] / v['truth']:.0%})" for k, v in stats.items() if v["truth"]}
    return {"companies": len(TICKERS), "edits_per_type_per_company": EDITS_PER_TYPE, "recall_by_type": recall,
            "precision": f"{correct}/{reported} ({correct / reported:.0%})" if reported else "n/a"}


def real_new_check(session):
    out = []
    for t in TICKERS:
        new_text, f_new = risk_factors(t, session, 0)
        old_text, f_old = risk_factors(t, session, 1)
        r = dd.compare_texts(old_text, new_text)
        old_paras = [p["text"] for p in dd.split_paragraphs(old_text)]
        not_new = []
        for c in r["changes"]:
            if c["kind"] != "new":
                continue
            best = max((difflib.SequenceMatcher(None, c["new"], o, autojunk=False).ratio() for o in old_paras), default=0)
            if best >= 0.8:
                not_new.append(round(best, 2))
        out.append({"ticker": t, "pair": f"{f_old['filing_date']} -> {f_new['filing_date']}", **r["counts"],
                    "new_with_close_prior_match": len(not_new)})
    return out


SEEDS = [7, 11, 23, 42, 99]


def synthetic_multi_seed(session):
    """The synthetic benchmark over several random seeds, summed, for a stable figure."""
    global SEED
    totals = {}
    for seed in SEEDS:
        SEED = seed
        r = synthetic(session)
        for k, v in list(r["recall_by_type"].items()) + [("precision", r["precision"])]:
            n, d = v.split(" ")[0].split("/")
            t = totals.setdefault(k, [0, 0])
            t[0] += int(n)
            t[1] += int(d)
    return {"seeds": SEEDS, "companies": len(TICKERS),
            **{k: f"{n}/{d} ({n / d:.0%})" for k, (n, d) in totals.items()}}


if __name__ == "__main__":
    s = sec_utils.make_sec_session()
    syn = synthetic_multi_seed(s)
    real = real_new_check(s)
    print(json.dumps({"synthetic": syn, "real_pairs": real}, indent=1))
    total_new = sum(r["new"] for r in real)
    false_new = sum(r["new_with_close_prior_match"] for r in real)
    print(f"\nReal pairs: {false_new} of {total_new} 'new' paragraphs had a close match (ratio >= 0.8) in the prior year")
    sys.exit(0)
