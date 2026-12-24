"""The audit script as a program: a broken data tree is reported, never crashes the run or touches the repository."""
import subprocess
import sys
from pathlib import Path

from scripts.audit import audit_all as audit

ROOT = Path(__file__).resolve().parents[1]


def test_an_empty_data_tree_fails_and_still_gets_a_report(tmp_path):
    (tmp_path / "data").mkdir()
    done = subprocess.run([sys.executable, "scripts/audit/audit_all.py", "--fast", "--data-dir", tmp_path / "data",
                           "--cache-dir", tmp_path / "cache", "--report-dir", tmp_path / "reports"],
                          cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert done.returncode == 1 and "AUDIT:" in done.stdout, done.stderr[-2000:]
    report = (tmp_path / "reports/audit_report_fast.md").read_text(encoding="utf-8")
    assert "AUDIT CRASHED" in report and str(tmp_path) not in report  # Error types only, no local paths.
    assert not (tmp_path / "cache").exists() and list((tmp_path / "data").iterdir()) == []


def test_a_crashing_section_does_not_stop_the_others(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "RESULTS", [])
    called = []

    def broken(root):
        raise RuntimeError("secret path")
    sections = ("audit_boundaries", "audit_rail", "audit_hubs", "audit_freight", "audit_demographics", "audit_geoparquet",
                "audit_catalog", "check_baseline", "audit_route_detours")
    for name in sections:
        monkeypatch.setattr(audit, name, lambda root, name=name: called.append(name))
    monkeypatch.setattr(audit, "audit_hubs", broken)
    monkeypatch.setattr(audit, "audit_roads", lambda root, fast: called.append("audit_roads"))
    results = audit.run_audit(tmp_path, fast=True)
    assert set(called) == {*sections, "audit_roads"} - {"audit_hubs"}
    assert ("broken", "AUDIT CRASHED", "RuntimeError") in {(r["dataset"], r["check"], r["detail"]) for r in results}


def test_the_report_table_escapes_cells():
    results = [{"dataset": "d", "check": "a|b", "status": "PASS", "severity": "FAIL", "detail": "x\ny"}]
    assert "| d | a\\|b | PASS | FAIL | x y |" in audit._markdown_table(audit.pd.DataFrame(results))
