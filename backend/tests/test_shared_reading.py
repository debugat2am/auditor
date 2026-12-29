"""Sharing the work between helpers changes the time, never the result. The file is invented."""

import subprocess

import pymupdf
import pytest

from app.services import table_reader
from app.services.table_reader import read_tables, spare_workers, tables_by_page


@pytest.fixture(scope="module")
def ruled():
    doc = pymupdf.open()
    for n in range(1, 8):
        page = doc.new_page()
        for y in (100, 130, 160):
            page.draw_line((60, y), (300, y))
        for x in (60, 180, 300):
            page.draw_line((x, 100), (x, 160))
        for x, y, words in ((70, 120, "Revenue ₹"), (190, 120, f"{n}00.00"), (70, 150, "Profit"), (190, 150, f"({n}.50)")):
            page.insert_text((x, y), words)
    return doc.tobytes()


@pytest.mark.parametrize("workers", [2, 3, 7, 9])
def test_the_tables_do_not_depend_on_the_number_of_helpers(ruled, monkeypatch, workers):
    monkeypatch.setattr(table_reader, "LONG_FILE", 2)
    monkeypatch.setattr(table_reader, "spare_workers", lambda gb_each: workers)
    alone = read_tables(ruled)
    assert list(alone) == list(range(1, 8)) and alone[3][0][0][1] == "300.00"
    assert tables_by_page(ruled, 7) == alone == table_reader._shared(ruled, 7, workers)


def test_a_failed_helper_means_reading_as_before(ruled, monkeypatch):
    monkeypatch.setattr(table_reader, "LONG_FILE", 2)
    monkeypatch.setattr(table_reader, "spare_workers", lambda gb_each: 2)
    def broken(*_a, **_k):
        raise OSError("no processes left")
    monkeypatch.setattr(subprocess, "Popen", broken)
    assert tables_by_page(ruled, 7) == read_tables(ruled)


def test_a_missing_page_is_an_error_not_an_empty_page(ruled):
    with pytest.raises((ValueError, subprocess.SubprocessError)):
        table_reader._shared(ruled, 9, 2)


def test_a_small_machine_works_alone(monkeypatch):
    assert spare_workers(gb_each=10_000) == 1
    monkeypatch.setattr(table_reader.os, "sched_getaffinity", lambda _pid: {0, 1}, raising=False)
    assert spare_workers(gb_each=0.001) == 1
