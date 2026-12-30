# test_signals.py
"""
Regression tests for text signals, using phrasing taken from real 10-Ks
during the December 2026 audit. Offline. Run with: python test_signals.py
"""

import re

import intelligent_inference_engine as engine
from backend import bottleneck_detector as bd
from backend.negation import affirmed, is_negated


def _accounting_flag(text: str) -> bool:
    out = engine.InferenceEngine().analyze_for_hidden_insights({"mda": text}, "X")
    return any(i.category == "red_flag" and "Accounting" in i.insight for i in out)


def test_negation_core():
    s = "We have not experienced any shortage of GPUs."
    assert is_negated(s, s.index("shortage"))
    s = "We had no backlog last year, but supply is now constrained."
    assert not is_negated(s, s.index("constrained"))  # clause break ends the negation
    s = "Supply could be constrained."
    assert not is_negated(s, s.index("constrained"))  # a hypothetical is still a stated risk
    assert len(affirmed(re.compile("shortage"), "No shortage here, but a shortage there.")) == 1
    print("PASS test_negation_core")


def test_detectors_ignore_negated_constraints():
    neg = "We have not experienced any shortage of GPUs and do not anticipate supply constraints for accelerators."
    assert bd.detect_bottleneck_signals({"mda": neg}) == []
    pos = "We have experienced shortages of GPUs and supply constraints for accelerators."
    assert [s["category_key"] for s in bd.detect_bottleneck_signals({"mda": pos})] == ["ai_compute"]
    assert bd.detect_own_tightness("We do not expect demand to exceed supply in fiscal 2027.")["mentions"] == 0
    assert bd.detect_own_tightness(
        "Robust overall DRAM and NAND demand and constrained supply has led to increased pricing.")["mentions"] == 1
    print("PASS test_detectors_ignore_negated_constraints")


def test_accounting_red_flag_boilerplate_is_not_flagged():
    boilerplate = [
        # Exhibit-list title present in nearly every 10-K (flagged 8 of 8 companies before the fix).
        "3.1 Amended and Restated Certificate of Incorporation of the registrant.",
        # Standard auditor's report language (flagged 6 of 8 after the first fix).
        "Our audit included obtaining an understanding of internal control over financial reporting, "
        "assessing the risk that a material weakness exists, and testing and evaluating the design.",
        "Management concluded there was no material weakness in internal control over financial reporting.",
        "In May 2024, we announced a ten-for-one stock split, effected through an amendment to our restated certificate.",
    ]
    for text in boilerplate:
        assert not _accounting_flag(text), text
    print("PASS test_accounting_red_flag_boilerplate_is_not_flagged")


def test_accounting_red_flag_real_problems_are_flagged():
    real = [
        "We have identified material weaknesses in our disclosure controls and procedures and internal control.",
        "Subsequent to the change of auditors, the firm identified certain matters that led to a restatement "
        "of previously issued financial statements.",
        "Management concluded that internal control over financial reporting was not effective due to the material weakness.",
        "There is substantial doubt about our ability to continue as a going concern.",
    ]
    for text in real:
        assert _accounting_flag(text), text
    print("PASS test_accounting_red_flag_real_problems_are_flagged")


if __name__ == "__main__":
    test_negation_core()
    test_detectors_ignore_negated_constraints()
    test_accounting_red_flag_boilerplate_is_not_flagged()
    test_accounting_red_flag_real_problems_are_flagged()
    print("\nAll signal tests passed.")
