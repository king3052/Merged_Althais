"""tables.py: clinics' real exports (encodings, separators, report titles) read the same as a clean CSV."""
import io

import pytest
from openpyxl import Workbook

import tables
import trials as T


@pytest.mark.parametrize("name,data", [
    ("p.csv", "﻿Patient ID,DOB,Sex\r\n1,1960-01-02,F\r\n".encode()),
    ("p.csv", b"Patient ID;DOB;Sex\n1;1960-01-02;F\n"),
    ("p.txt", b"Patient ID\tDOB\tSex\n1\t1960-01-02\tF\n"),
    ("p.csv", b"Patient ID|DOB|Sex\n1|1960-01-02|F\n"),
    ("p.csv", "Patient ID,DOB,Sex\n1,1960-01-02,F\n".encode("cp1252")),
])
def test_separators_and_encodings(name, data):
    assert tables.read(name, data) == (["Patient ID", "DOB", "Sex"], [["1", "1960-01-02", "F"]])


def test_windows_encoded_names_survive():
    h, rows = tables.read("p.csv", "Patient ID,Name\n1,José Núñez\n".encode("latin-1"))
    assert rows == [["1", "José Núñez"]]


def test_report_titles_above_the_column_names_are_skipped():
    wb = Workbook()
    ws = wb.active
    for r in (["Clinic report - patients"], ["Printed 12/15/2026"], [], ["MRN", "Date of Birth", "Gender"], ["A1", None, "Female"]):
        ws.append(r)
    import datetime as dt
    ws["B5"] = dt.datetime(1960, 1, 2)
    b = io.BytesIO()
    wb.save(b)
    assert tables.read("p.xlsx", b.getvalue()) == (["MRN", "Date of Birth", "Gender"], [["A1", "1960-01-02", "Female"]])
    assert tables.read("p.csv", b"Patient list\n\nMRN,DOB\nA1,1960-01-02\n") == (["MRN", "DOB"], [["A1", "1960-01-02"]])


def test_files_it_cant_read_say_what_to_do():
    for name, data, says in (("old.xls", b"\xd0\xcf\x11\xe0", ".xlsx or CSV"), ("p.csv", b"", "empty"), ("p.xlsx", b"PK not really", "Excel")):
        with pytest.raises(ValueError, match=r"\.xlsx|empty|Excel") as e:
            tables.read(name, data)
        assert says in str(e.value)


@pytest.mark.parametrize("header,dob", [("Patient Number,Birthdate,Gender", "03/04/1955"), ("Account,DOB,Sex", "1955-03-04"),
                                        ("PatientID,Date of Birth,Gender", "4-Mar-1955"), ("MRN,Birth Date,Sex", "19550304"),
                                        ("Chart #,DOB,Sex", "3/4/55"), ("Pt ID,Date of birth,Sex", "Mar 4, 1955")])
def test_trial_patients_from_other_ehrs_headers_and_dates(header, dob):
    q = '"' if "," in dob else ""
    data = f"{header}\nC1,{q}{dob}{q},F\n".encode()
    pts, rep = T.merge_files([("p.csv",) + T.read_table("p.csv", data)], identified=True, today="2026-12-15")
    assert [(p.age, p.sex) for p in pts] == [(71, "F")] and rep["without_age"] == 0
