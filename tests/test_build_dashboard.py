from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from build_dashboard import DASHBOARD_DIR, main, render  # noqa: E402

TEMPLATE = (DASHBOARD_DIR / "template.html").read_text(encoding="utf-8")


def test_template_is_ascii_only():
    """Literal non-ASCII symbols rendered as mojibake when served without a
    UTF-8 charset; entities and \\u escapes render the same on any host."""
    offenders = sorted({hex(ord(c)) for c in TEMPLATE if ord(c) > 127})
    assert offenders == []


def test_render_embeds_data_that_cannot_close_the_script_tag():
    html = render(TEMPLATE, {"note": "</script><b>x"}, {"text": "a </script> b"})
    assert "</script><b>x" not in html
    assert "<\\/script><b>x" in html
    assert html.isascii()


def test_render_requires_each_placeholder_exactly_once():
    with pytest.raises(ValueError, match="__COMMENTARY_JSON__"):
        render("<p>__SNAPSHOT_JSON__</p>", {}, None)


def test_main_renders_without_commentary(tmp_path):
    (tmp_path / "template.html").write_text(TEMPLATE, encoding="utf-8")
    (tmp_path / "snapshot.json").write_text(json.dumps({"flows": {"available": False}}), encoding="utf-8")

    main(tmp_path)

    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert '<script type="application/json" id="commentary-data">null</script>' in html


def test_commentary_rebuilt_on_revised_fund_rows(tmp_path):
    snapshot = json.loads((DASHBOARD_DIR / "snapshot.json").read_text())
    snapshot["flows"]["latest_week"]["by_fund"][0]["flow_usd"] += 12345
    (tmp_path / "template.html").write_text(TEMPLATE)
    (tmp_path / "snapshot.json").write_text(json.dumps(snapshot))
    (tmp_path / "commentary.json").write_text('{"text":"stale outlook"}')
    main(tmp_path)
    commentary = json.loads((tmp_path / "commentary.json").read_text())
    assert commentary["snapshot_generated_at"] == snapshot["generated_at"]
    assert "+12,345.00" in commentary["text"]
    assert "stale outlook" not in (tmp_path / "index.html").read_text()


@pytest.mark.parametrize("exported_mbs_subtotals", [False, True])
def test_browser_script_renders_aum_matched_ici_and_dated_mbs(exported_mbs_subtotals):
    """Execute the same page script served on Pages with a lightweight DOM."""
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the dashboard JavaScript smoke test")
    snapshot = json.loads((DASHBOARD_DIR / "snapshot.json").read_text())
    snapshot["flows"]["implied_mbs"] = [
        {"ticker": ticker, "flow_date": day, "flow_usd": amount, "mbs_weight_pct": 100,
         "implied_mbs_flow_usd": amount}
        for ticker, day, amount in [
            ("SPAB", "2026-12-04", 8_707_595.34), ("MBB", "2026-12-07", -25_901_913.61),
            ("IUSB", "2026-12-07", 9_479_017.89), ("SPMB", "2026-12-04", 0),
            ("AGG", "2026-12-07", 0), ("GNMA", "2026-12-07", 0),
            ("MISSING", "2026-12-07", None),
        ]
    ]
    snapshot["flows"]["implied_mbs_total"] = -7_715_300.38
    snapshot["flows"].pop("implied_mbs_by_date", None)
    if exported_mbs_subtotals:
        snapshot["flows"]["implied_mbs_by_date"] = [
            {"flow_date": "2026-12-07", "n_funds": 4, "implied_mbs_flow_usd": -16_422_895.72},
            {"flow_date": "2026-12-04", "n_funds": 2, "implied_mbs_flow_usd": 8_707_595.34},
        ]
    latest = snapshot["flows"]["weekly"][-1]
    latest.update(starting_aum_usd=1211653619608.62, n_funds_with_starting_aum=70, n_funds=70,
                  starting_aum_asof_min="2026-11-27", starting_aum_asof_max="2026-11-27",
                  flow_bps_of_starting_aum=-19.06)
    snapshot["flows"]["weekly"][-2].update(starting_aum_usd=1200000000000, n_funds_with_starting_aum=1)
    lw = snapshot["flows"]["latest_week"]
    for f in lw["by_fund"]:
        f["to_date"] = lw["week_end"]  # Friday endpoints alone must not earn a green chip.
    lw["session_coverage"] = {"status": "partial", "full_session_n_funds": 43,
                              "expected_flow_dates": ["Mon", "Tue", "Wed", "Thu", "Fri"]}
    snapshot["ici_comparison"] = [
        {"week_start": "2026-11-19", "week_end": "2026-11-24", "panel_n_funds": 70,
         "panel_total": 3000000000, "panel_ex_bills": 1200000000, "ici_etf_bond": 11430000000,
         "ici_combined_bond": -4219000000, "direction_etf": "same", "direction_combined": "opposite"},
        {"week_start": "2026-11-25", "week_end": "2026-12-02", "panel_n_funds": 70,
         "panel_total": 0, "ici_etf_bond": 0, "direction_etf": None, "coverage_note": "Partial observations"},
    ]
    html = render(TEMPLATE, snapshot, None)
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    fixture = """
    class Node {
      constructor(tag = '') {
        this.tagName = tag; this.children = []; this.own = ''; this.attrs = {}; this.events = {};
        this.style = {}; this.offsetWidth = 150;
      }
      setAttribute(key, value) { this.attrs[key] = value; if (key === 'hidden') this.hidden = true; }
      removeAttribute(key) { delete this.attrs[key]; }
      addEventListener(key, callback) { this.events[key] = callback; }
      getBoundingClientRect() { return {left:10, width:280}; }
      append(...children) { this.children.push(...children); }
      set textContent(v) { this.own = v; this.children = []; }
      get textContent() { return this.own + this.children.map(x => typeof x === 'string' ? x : x.textContent).join(' '); }
    }
    const fixtures = {};
    global.document = {
      documentElement: new Node(), createElement: (tag) => new Node(tag), createElementNS: (_, tag) => new Node(tag),
      createTextNode: String, getElementById: (id) => fixtures[id] ||= new Node(),
      addEventListener: () => {}
    };
    global.window = {addEventListener: () => {}};
    global.getComputedStyle = () => ({getPropertyValue: () => ''});
    const assert = require('node:assert/strict');
    """
    code = (
        fixture
        + f"document.getElementById('snapshot-data').textContent = {json.dumps(scripts[0])};\n"
        + f"document.getElementById('commentary-data').textContent = {json.dumps(scripts[1])};\n"
        + scripts[2]
        + r"""
        assert.match(fixtures['week-chip'].textContent, /partial observations/);
        assert.match(fixtures['week-sub'].textContent, /43 of .* have all 5/);
        assert.match(fixtures['week-tiles'].textContent, /Starting ETF assets.*\$1\.212T/);
        assert.match(fixtures['weekly-aum'].textContent, /Starting AUM.*2026-11-27.*-19.1 bp/);
        assert.match(fixtures['weekly-aum'].textContent, /Incomplete/);
        assert.match(fixtures['ici-comparison'].textContent, /2026-11-19 to 2026-11-24.*Agree.*Diverge/);
        assert.match(fixtures['ici-comparison'].textContent, /2026-11-25 to 2026-12-02.*Not scored.*Partial observations/);
        assert.match(fixtures['ici-chart'].textContent, /Nov/);
        const chart = fixtures['weekly-chart'];
        const [scroller, tip] = chart.children;
        const [svg, hitbox] = scroller.children[0].children;
        const weeks = JSON.parse(fixtures['snapshot-data'].textContent).flows.weekly;
        const dates = svg.children.filter(node => node.tagName === 'text' && node.attrs['text-anchor'] === 'middle');
        assert.ok(dates.length > 0 && dates.length < weeks.length);
        assert.ok(dates.every(date => !date.textContent.includes('$')));
        assert.equal(hitbox.children.length, weeks.length);
        const last = hitbox.children.at(-1);
        assert.equal(tip.hidden, true);
        assert.match(last.attrs['aria-label'], /Week of .*Net total.*Rates.*Credit.*Mixed/);
        last.events.pointerenter({pointerType:'mouse'});
        assert.equal(tip.hidden, false);
        assert.match(tip.textContent, /Net total.*Rates.*Credit.*Mixed/);
        last.events.pointerleave();
        chart.events.pointerleave();
        assert.equal(tip.hidden, true);
        last.events.pointerenter({pointerType:'touch'});
        assert.equal(tip.hidden, true);
        last.events.click();
        assert.equal(tip.hidden, false);
        assert.equal(last.attrs['aria-pressed'], 'true');
        last.events.keydown({key:'Escape'});
        assert.equal(tip.hidden, true);
        assert.equal(last.attrs['aria-pressed'], 'false');
        const mbs = fixtures['mbs'].textContent;
        assert.match(mbs, /Latest subtotal \(4 funds\) Dec 7.*\u2212\$16\.4M.*MBB.*Earlier subtotal \(2 funds\) Dec 4.*\+\$8\.7M.*SPAB/);
        assert.doesNotMatch(mbs, /\$7\.7M/);
        """
    )
    result = subprocess.run([node], input=code, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
