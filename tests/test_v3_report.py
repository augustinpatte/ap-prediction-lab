import json

from appl.research_reporting import v3_report as R


def a2(lo, est, hi, n_events, sd, lo_adv=None):
    def econ(l, e, h):
        return {"n_events": n_events, "n_positions": n_events, "mean_spread_cost": 0.01, "mean_fee_cost": 0.005, "mean_entry_price": 0.5,
                "net_per_dollar": {"est": e, "lo": l, "hi": h, "p": 0.5}}
    return {"scenarios": {"primary": {"by_split": {"a2": {"economics": econ(lo, est, hi)}}},
                          "adverse(spread_x2,fees_x2)": {"by_split": {"a2": {"economics": econ(lo_adv if lo_adv is not None else lo, est, hi)}}}},
            "power": {"event_sd_net_per_dollar": sd}}


def test_yes_is_impossible_on_l2_evidence_even_with_a_positive_lower_bound():
    ans = R.answer(a2(0.02, 0.05, 0.08, 500, 0.5))
    assert ans["answer"] == "INCONCLUSIVE" and "L3 or L4" in ans["why"]


def test_negative_result_with_adequate_power_is_NO_and_underpowered_is_inconclusive():
    assert R.answer(a2(-0.05, -0.02, 0.01, 5000, 0.5))["answer"] == "NO"
    assert R.answer(a2(-0.4, -0.1, 0.2, 30, 0.9))["answer"] == "INCONCLUSIVE"


def test_adverse_cost_failure_blocks_the_promising_label():
    ans = R.answer(a2(0.02, 0.05, 0.08, 500, 0.5, lo_adv=-0.01))
    assert "net-positive with a lower confidence bound above zero" not in ans["why"]


def test_missing_independent_test_is_inconclusive():
    assert R.answer(None)["answer"] == "INCONCLUSIVE"


def test_dashboard_embeds_valid_json_and_escapes_script_end_tags(tmp_path):
    from appl.config import Config
    cfg = Config()
    ans = R.answer(a2(0.02, 0.05, 0.08, 500, 0.5))
    html = R.build_dashboard(cfg, {"dev": None, "a2": a2(0.02, 0.05, 0.08, 500, 0.5), "d": None}, ans, {"x</script>": {"n_in_class": 1, "examples": [{"a": "</script>"}]}})
    start = html.index("const DATA=") + len("const DATA=")
    end = html.index(";\nconst D=DATA") if ";\nconst D=DATA" in html else html.index(";", start + 100000) if False else html.index(";const D=DATA")
    json.loads(html[start:end].replace("<\\/", "</"))
    assert "</script></script>" not in html
