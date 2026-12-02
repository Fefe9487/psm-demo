"""Tests for 凌網 UI redesign, 表1.0-1 schema/fields, and V8.4 logic bug fixes."""

from __future__ import annotations

import pathlib
import re
import sqlite3
import urllib.parse

from fastapi.testclient import TestClient

from psm import db, wizard
from psm.db import init_schema
from psm.enums import WIZARD_SITE_ID
from psm.web import app


def _client(tmp_path, monkeypatch, name="ui.sqlite"):
    monkeypatch.setattr("psm.db.db_path", lambda: tmp_path / name)
    monkeypatch.setattr("psm.web.db_path", lambda: tmp_path / name)
    monkeypatch.setattr("psm.wizard.db_path", lambda: tmp_path / name)
    return TestClient(app)


def test_site_org_chart_and_dept_fields_persist_and_migrate(tmp_path, monkeypatch):
    db_file = tmp_path / "migrate_101.sqlite"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE site (
            site_id TEXT PRIMARY KEY,
            company_name TEXT NOT NULL,
            site_name TEXT NOT NULL,
            scope TEXT NOT NULL,
            applicant_name TEXT NOT NULL,
            assessment_base_date TEXT NOT NULL,
            worker_count INTEGER NOT NULL DEFAULT 0,
            declare_no_contractor INTEGER NOT NULL DEFAULT 0,
            declare_no_hotwork INTEGER NOT NULL DEFAULT 0,
            declare_no_equipment_types TEXT NOT NULL DEFAULT '',
            declare_no_incident_5y INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE department (
            dept_id TEXT PRIMARY KEY,
            site_id TEXT NOT NULL,
            name TEXT NOT NULL,
            parent_dept_id TEXT,
            headcount INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    init_schema(conn)
    site_cols = {r[1] for r in conn.execute("PRAGMA table_info(site)")}
    dept_cols = {r[1] for r in conn.execute("PRAGMA table_info(department)")}
    assert {"worker_count_note", "org_chart_name", "org_chart_date", "org_chart_path"} <= site_cols
    assert {"supervisor", "note"} <= dept_cols
    conn.close()

    client = _client(tmp_path, monkeypatch, "ui_101.sqlite")
    r = client.post(
        "/wizard/1",
        data={
            "company_name": "測試化學公司",
            "site_name": "大園廠",
            "scope": "甲類作業區",
            "applicant_name": "陳廠長",
            "assessment_base_date": "2026-03-31",
            "worker_count": "120",
            "worker_count_note": "正職95人、常駐承攬25人",
            "org_chart_name": "大園組織圖_2026.pdf",
            "org_chart_date": "2026-01-15",
        },
        files={"org_chart_file": ("org_2026.pdf", b"%PDF-1.4 org", "application/pdf")},
        follow_redirects=False,
    )
    assert r.status_code in (303, 200)

    # Second save without file upload should preserve existing org_chart_path
    r2 = client.post(
        "/wizard/1",
        data={
            "company_name": "測試化學公司",
            "site_name": "大園廠",
            "scope": "甲類作業區",
            "applicant_name": "陳廠長",
            "assessment_base_date": "2026-03-31",
            "worker_count": "125",
            "worker_count_note": "正職100人、常駐承攬25人",
        },
        follow_redirects=False,
    )
    assert r2.status_code in (303, 200)

    r_dept = client.post(
        "/wizard/1/dept",
        data={
            "dept_id": "D-OPS",
            "name": "操作課",
            "headcount": "45",
            "parent_dept_id": "",
            "supervisor": "林課長",
            "note": "含輪班操作人員",
        },
        follow_redirects=False,
    )
    assert r_dept.status_code in (303, 200)

    page = client.get("/wizard/1").text
    assert "正職100人、常駐承攬25人" in page
    assert "大園組織圖_2026.pdf" in page
    assert "2026-01-15" in page
    assert "林課長" in page
    assert "含輪班操作人員" in page

    report = client.get("/report").text
    assert "大園組織圖_2026.pdf" in report
    assert "林課長" in report


def test_b1_flag_checkboxes_can_uncheck(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, "b1.sqlite")
    client.post("/wizard/defaults", data={"step": "1"})

    # Check sop_no_temp then uncheck it
    client.post("/wizard/flags", data={"step": "4", "sop_no_temp": ["0", "1"]})
    assert "checked" in client.get("/wizard/4").text.split('name="sop_no_temp" value="1"', 1)[1].split(">", 1)[0]
    client.post("/wizard/flags", data={"step": "4", "sop_no_temp": "0"})
    assert "checked" not in client.get("/wizard/4").text.split('name="sop_no_temp" value="1"', 1)[1].split(">", 1)[0]

    # Check moc_no_case then uncheck it
    client.post("/wizard/flags", data={"step": "10", "moc_none": "否", "moc_def": "是", "moc_no_case": ["0", "1"]})
    assert "checked" in client.get("/wizard/10").text.split('name="moc_no_case" value="1"', 1)[1].split(">", 1)[0]
    client.post("/wizard/flags", data={"step": "10", "moc_none": "否", "moc_def": "是", "moc_no_case": "0"})
    assert "checked" not in client.get("/wizard/10").text.split('name="moc_no_case" value="1"', 1)[1].split(">", 1)[0]


def test_b2_b3_b4_b5_templates_and_per_process_state(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, "b2345.sqlite")
    client.post("/wizard/defaults", data={"step": "1"})
    client.post(
        "/wizard/1/process",
        data={
            "process_id": "P-SEC",
            "name": "第二製程",
            "operating_dept_id": "D-OPS",
            "mode": "continuous",
            "overview": "原始第二製程概述",
        },
    )

    # B3: saving overview for P-SEC does not overwrite P-TANK or global overview
    client.post("/wizard/flags", data={"step": "1", "ov_process": "P-SEC", "overview": "更新第二製程概述"})
    conn = sqlite3.connect(tmp_path / "b2345.sqlite")
    conn.row_factory = sqlite3.Row
    procs = {r["process_id"]: r["overview"] for r in conn.execute("SELECT process_id, overview FROM process")}
    assert procs["P-SEC"] == "更新第二製程概述"
    assert procs["P-TANK"] != "更新第二製程概述"
    conn.close()

    # B2: saving rxn flags for first process hydrates on GET /wizard/1
    first_pid = sorted(procs.keys())[0]
    client.post(
        "/wizard/flags",
        data={"step": "1", "rxn_process": first_pid, "no_reaction_proc": "1", "rxn_types": ["氧化"]},
    )
    html = client.get("/wizard/1").text
    assert 'id="rxn-no-proc"' in html
    assert "data-rxn-state" in html
    assert html.count('class="sec lw-subtable"') == 16
    assert "收合導覽" in html
    assert "展開完整導覽" in html

    # B4: 表1.8-1 table header no longer duplicates 位置 / 區域 as area_code twice
    assert "<tr><th>區域編號</th><th>區域名稱</th><th>樓層</th>" in html

    # B5: balanced divs across all wizard templates
    for p in sorted((pathlib.Path(__file__).resolve().parents[1] / "psm/templates/wizard").glob("*.html")):
        txt = p.read_text(encoding="utf-8")
        assert len(re.findall(r"<div\b", txt)) == len(re.findall(r"</div>", txt)), p.name
        assert len(re.findall(r"<section\b", txt)) == len(re.findall(r"</section>", txt)), p.name


def test_modal_triggers_present_across_wizard_chapters(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, "modals.sqlite")
    client.post("/wizard/defaults", data={"step": "1"})

    s1 = client.get("/wizard/1").text
    assert 'data-open-modal="form-site"' in s1
    assert 'data-open-modal="form-13-overview"' in s1
    assert 'data-open-modal="form-14-flags"' in s1
    assert 'data-open-modal="form-equipment-materials"' in s1
    assert 'data-add-form="form-limit-review"' in s1
    assert 'data-modal-size="wide"' in s1

    s2 = client.get("/wizard/2").text
    assert 'data-open-modal="form-21-methods"' in s2
    assert 'data-open-modal="form-22-qty"' in s2

    s3 = client.get("/wizard/3").text
    assert 'data-add-form="form-labor"' in s3
    assert 'data-open-modal="form-32-proc"' in s3

    s8 = client.get("/wizard/8").text
    assert 'data-new-form="form-mi-fail"' in s8
    assert 'data-new-form="form-mi-fail-gap"' in s8

    s9 = client.get("/wizard/9").text
    assert 'data-add-form="form-91"' in s9
    assert 'data-open-modal="form-9-yn"' in s9

    s14 = client.get("/wizard/14").text
    assert 'data-new-form="form-secret-upload"' in s14


def test_overpressure_moved_to_equipment_and_enforced_in_15(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, "overpressure.sqlite")
    client.post("/wizard/defaults", data={"step": "1"})

    s1 = client.get("/wizard/1").text
    proc_form = s1.split('id="form-process"', 1)[1].split("</form>", 1)[0]
    eq_form = s1.split('id="form-equipment"', 1)[1].split("</form>", 1)[0]
    assert 'name="has_overpressure"' not in proc_form
    assert 'name="has_overpressure"' in eq_form
    assert "<th>超壓保護</th>" in s1

    created = client.post(
        "/wizard/1/equipment",
        data={
            "equipment_id": "V-999",
            "name": "高壓緩衝槽",
            "process_id": "P-TANK",
            "maint_dept_id": "D-MAINT",
            "equipment_type": "壓力容器與儲槽",
            "phase_class": "氣體",
            "has_overpressure": "on",
        },
        headers={"X-PSM-Partial": "1"},
    )
    assert created.status_code == 200
    assert created.json()["row"]["has_overpressure"] == 1

    conn = db.connect(tmp_path / "overpressure.sqlite")
    try:
        gaps = wizard.operating_review_gaps(conn, WIZARD_SITE_ID)
        assert any("V-999" in g and "超壓保護" in g for g in gaps)
    finally:
        conn.close()

    no_pressure = client.post(
        "/wizard/1/limit",
        data={
            "equipment_id": "V-999",
            "no_parameter_reason": "嘗試全部略過",
            "batch_na_reason": "連續操作",
            "cas": "7664-39-3|P-TANK|SDS-HF-001",
        },
        follow_redirects=False,
    )
    assert "err=" in no_pressure.headers["location"]

    no_upper = client.post(
        "/wizard/1/limit",
        data={
            "equipment_id": "V-999",
            "review_parameter": "壓力",
            "p_unit": "bar(g)",
            "p_high_na_reason": "無上限",
            "p_design_low": "1",
            "p_safety_low": "0.5",
            "batch_na_reason": "連續操作",
            "cas": "7664-39-3|P-TANK|SDS-HF-001",
        },
        follow_redirects=False,
    )
    assert "err=" in no_upper.headers["location"]

    valid = client.post(
        "/wizard/1/limit",
        data={
            "equipment_id": "V-999",
            "review_parameter": "壓力",
            "p_unit": "bar(g)",
            "p_design_high": "10",
            "p_safety_high": "12",
            "p_low_na_reason": "大氣壓力為下限",
            "batch_na_reason": "連續操作",
            "cas": "7664-39-3|P-TANK|SDS-HF-001",
        },
        follow_redirects=False,
    )
    assert "err=" not in valid.headers["location"]

    conn = db.connect(tmp_path / "overpressure.sqlite")
    try:
        gaps_after = wizard.operating_review_gaps(conn, WIZARD_SITE_ID)
        assert not any("V-999" in g for g in gaps_after)
    finally:
        conn.close()


def test_demo_databases_redesigned_without_overpressure_or_type_gaps():
    root = pathlib.Path(__file__).resolve().parents[1]
    checks = (
        (root / "data/demo_cases/petrochemical-complete.sqlite", WIZARD_SITE_ID, ["C-301", "R-301", "T-101", "V-301"], True),
        (root / "data/demo_cases/hf-incident.sqlite", WIZARD_SITE_ID, ["T-101"], False),
        (root / "data/demo_cases/zero-accident-contractors.sqlite", WIZARD_SITE_ID, ["T-101"], False),
        (root / "data/psm_demo_hf.sqlite", "DEMO-SITE", ["T-101"], False),
    )
    for db_file, sid, expected_op, require_complete_15 in checks:
        conn = db.connect(db_file)
        try:
            assert not conn.execute("PRAGMA foreign_key_check").fetchall(), db_file.name
            assert conn.execute("SELECT COUNT(*) FROM process WHERE has_overpressure=1").fetchone()[0] == 0
            actual_op = [r[0] for r in conn.execute("SELECT equipment_id FROM equipment WHERE has_overpressure=1 ORDER BY equipment_id")]
            assert actual_op == expected_op, db_file.name
            if require_complete_15:
                assert wizard.operating_review_gaps(conn, sid) == []
                assert wizard.legal_certificate_gaps(conn, sid) == []
        finally:
            conn.close()


def test_portaled_modal_gates_sync_across_wizard_and_table_ux():
    root = pathlib.Path(__file__).resolve().parents[1]
    wiz_js = (root / "psm/static/wizard.js").read_text(encoding="utf-8")
    ux_js = (root / "psm/static/table_ux.js").read_text(encoding="utf-8")
    assert ".lw-modal-placeholder" in wiz_js
    assert "window.PsmApplyGates = applyGates" in wiz_js
    assert "placeholder._lwForm = form" in ux_js
    assert "window.PsmApplyGates()" in ux_js


def test_section_18_row_without_cas_renders_without_500(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, "s18_nocas.sqlite")
    client.post("/wizard/defaults", data={"step": "1"})
    client.post("/wizard/flags", data={"step": "1", "no_explosion": "0"})
    res = client.post(
        "/wizard/row",
        data={
            "step": "1",
            "section": "1.8",
            "area_code": "AREA-A",
            "floor": "1F",
            "comp": "HF",
        },
        follow_redirects=False,
    )
    assert res.status_code == 303
    page = client.get("/wizard/1")
    assert page.status_code == 200
    assert "AREA-A" in page.text
    assert "1F" in page.text


def test_delete_forms_keep_row_id_and_18_requires_area_code(tmp_path, monkeypatch):
    root = pathlib.Path(__file__).resolve().parents[1]
    ux_js = (root / "psm/static/table_ux.js").read_text(encoding="utf-8")
    assert 'action.indexOf("/delete") >= 0 || action.indexOf("/unlink") >= 0' in ux_js

    client = _client(tmp_path, monkeypatch, "delete_18.sqlite")
    client.post("/wizard/defaults", data={"step": "1"})
    client.post("/wizard/flags", data={"step": "1", "no_explosion": "0"})

    blank_reject = client.post(
        "/wizard/row",
        data={"step": "1", "section": "1.8", "process_id": ""},
        follow_redirects=False,
    )
    assert "err=" in blank_reject.headers["location"]

    conn = db.connect(tmp_path / "delete_18.sqlite")
    try:
        from psm import filing as fil
        row_id = fil.add_row(conn, WIZARD_SITE_ID, "1.8", {"process_id": ""})
    finally:
        conn.close()

    deleted = client.post(
        "/wizard/row/delete",
        data={"step": "1", "row_id": str(row_id)},
        follow_redirects=False,
    )
    assert deleted.status_code == 303
    assert "err=" not in deleted.headers["location"]

    conn = db.connect(tmp_path / "delete_18.sqlite")
    try:
        assert not conn.execute("SELECT 1 FROM filing_row WHERE row_id=?", (row_id,)).fetchone()
    finally:
        conn.close()


def test_section_14_multiple_formulas_save_render_edit_and_validate(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, "rxn_multi.sqlite")
    client.post("/wizard/defaults", data={"step": "1"})

    # Reject when a second formula is missing its reaction heat
    bad = client.post(
        "/wizard/row",
        data={
            "step": "1",
            "section": "1.4",
            "process_id": "P-301",
            "kinds": "烷基化",
            "formula_item": ["C4H10 + C4H8 -> C8H18", "HF + H2O -> H3O+ + F-"],
            "heat_item": ["放熱，-98 kJ/mol", ""],
        },
        follow_redirects=False,
    )
    assert bad.status_code == 303
    assert "須填反應熱" in urllib.parse.unquote(bad.headers["location"])

    # Create a row with two chemical formulas & reaction heats
    ok = client.post(
        "/wizard/row",
        data={
            "step": "1",
            "section": "1.4",
            "process_id": "P-301",
            "kinds": "烷基化",
            "formula_item": ["C4H10 + C4H8 -> C8H18", "HF + NaOH -> NaF + H2O"],
            "heat_item": ["放熱，-98 kJ/mol", "中和放熱，-57 kJ/mol"],
        },
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert "err=" not in ok.headers["location"]

    page = client.get("/wizard/1")
    assert page.status_code == 200
    assert 'id="rxn-add-formula"' in page.text
    assert 'data-modal-size="wide"' in page.text
    assert '<div class="rxn-line"><span class="rxn-idx">1.</span> C4H10 + C4H8 -&gt; C8H18</div>' in page.text
    assert '<div class="rxn-line"><span class="rxn-idx">2.</span> HF + NaOH -&gt; NaF + H2O</div>' in page.text
    assert '<div class="rxn-line"><span class="rxn-idx">2.</span> 中和放熱，-57 kJ/mol</div>' in page.text

    report = client.get("/report")
    assert report.status_code == 200
    assert "C4H10 + C4H8 -&gt; C8H18<br>HF + NaOH -&gt; NaF + H2O" in report.text
    assert "formula_items" not in report.text

    conn = db.connect(tmp_path / "rxn_multi.sqlite")
    try:
        from psm import filing as fil
        rows = fil.list_rows(conn, WIZARD_SITE_ID, "1.4")
        assert len(rows) == 2
        row_id = rows[-1]["row_id"]
        assert len(rows[-1]["formula_items"]) == 2
    finally:
        conn.close()

    # Edit existing row to three formulas
    edited = client.post(
        "/wizard/row",
        data={
            "step": "1",
            "section": "1.4",
            "row_id": str(row_id),
            "process_id": "P-301",
            "kinds": "烷基化",
            "formula_item": ["Eq 1", "Eq 2", "Eq 3"],
            "heat_item": ["Heat 1", "Heat 2", "Heat 3"],
        },
        follow_redirects=False,
    )
    assert edited.status_code == 303
    assert "err=" not in edited.headers["location"]

    page2 = client.get("/wizard/1")
    assert '<span class="rxn-idx">3.</span> Eq 3</div>' in page2.text
    assert '<span class="rxn-idx">3.</span> Heat 3</div>' in page2.text

