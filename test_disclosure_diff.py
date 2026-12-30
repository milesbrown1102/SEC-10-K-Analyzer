# test_disclosure_diff.py
"""
Offline tests for backend/disclosure_diff.py: paragraph splitting, figure
masking, matching and change classification. The accuracy benchmark on real
filings is eval_disclosure_diff.py. Run with: python test_disclosure_diff.py
"""

from backend import disclosure_diff as dd

P1 = ("We depend on a limited number of suppliers for components used in our products, and any shortage "
      "could harm our ability to deliver products to customers on time.")
P2 = ("Our indebtedness could adversely affect our financial condition, and we may be unable to refinance "
      "our notes due in 2028 on acceptable terms or at all.")
P3 = ("In fiscal 2025, our ten largest customers accounted for 45% of total revenue, and the loss of any "
      "of them could materially reduce our revenue and profitability.")
NEW = ("We have identified a material weakness in our internal control over financial reporting related to "
       "revenue recognition, which could result in a restatement of our financial statements.")


def doc(*paras, heading="Risks Related to Our Business"):
    return "\n".join([heading, *paras, "12", "Table of Contents"])


def test_splitting_attaches_headings_and_drops_furniture():
    ps = dd.split_paragraphs(doc(P1, "• first item of a list", P2))
    assert [p["heading"] for p in ps] == ["Risks Related to Our Business"] * 2, ps
    assert "first item of a list" in ps[0]["text"]  # list items join their paragraph
    assert all("Table of Contents" not in p["text"] for p in ps)
    # A paragraph broken by a page break is rejoined.
    broken = ("We depend on a limited number of suppliers for components used in our products, and if any of them "
              "fail to deliver on time we could be unable to meet customer demand for our\n17\n"
              "data center products, which would reduce revenue and damage our relationships with customers.")
    assert len(dd.split_paragraphs(broken)) == 1
    print("PASS test_splitting_attaches_headings_and_drops_furniture")


def test_normalize_masks_figures_and_dates():
    assert dd.normalize("In fiscal 2025, 45% of revenue ($1.2 billion).") == \
        dd.normalize("In fiscal 2026, 52% of revenue ($1.9 billion).")
    print("PASS test_normalize_masks_figures_and_dates")


def test_identical_documents_have_no_changes():
    r = dd.compare_texts(doc(P1, P2, P3), doc(P1, P2, P3))
    assert r["counts"] == {"new": 0, "removed": 0, "modified": 0, "routine": 0, "unchanged": 3}, r["counts"]
    print("PASS test_identical_documents_have_no_changes")


def test_classifies_each_kind_of_change():
    old = doc(P1, P2, P3)
    p3_figures = P3.replace("2025", "2026").replace("45%", "58%")
    p1_rewritten = P1.replace("any shortage could harm our ability to deliver products to customers on time",
                              "recent shortages have already delayed shipments to several customers")
    new = doc(p1_rewritten, p3_figures, NEW)
    r = dd.compare_texts(old, new)
    kinds = {c["kind"]: c for c in r["changes"]}
    assert set(kinds) == {"modified", "routine", "new", "removed"}, r["counts"]
    assert kinds["removed"]["old"] == P2
    assert kinds["new"]["new"] == NEW and "Accounting and controls" in kinds["new"]["categories"]
    assert kinds["routine"]["old"] == P3
    ins = " ".join(s["text"] for s in kinds["modified"]["segments"] if s["op"] == "insert")
    assert "delayed shipments" in ins, kinds["modified"]["segments"]
    # The new accounting risk outranks a routine figures update.
    assert r["changes"][0]["kind"] == "new" and r["changes"][-1]["kind"] == "routine"
    print("PASS test_classifies_each_kind_of_change")


def test_categories():
    assert "Debt and refinancing" in dd.categories_for(P2)
    assert "Customer concentration" in dd.categories_for(P3)
    assert "Supplier and supply chain" in dd.categories_for(P1)
    print("PASS test_categories")


if __name__ == "__main__":
    test_splitting_attaches_headings_and_drops_furniture()
    test_normalize_masks_figures_and_dates()
    test_identical_documents_have_no_changes()
    test_classifies_each_kind_of_change()
    test_categories()
    print("\nAll disclosure diff tests passed.")
