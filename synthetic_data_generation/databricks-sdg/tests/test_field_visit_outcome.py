"""An attended visit's own completion takes priority over the work-order history."""
from pathlib import Path
import re
import sqlite3


SOURCE = Path(__file__).resolve().parents[1] / 'examples/sid_telco_template/source/business_projections.py'


def expression():
    sql = SOURCE.read_text().split("_add('operations.field_visit'",1)[1].split("_add('usage.usage_record'",1)[0]
    return re.search(r"(CASE WHEN appointment_status=.*?END) visit_outcome",sql,re.S).group(1)


def outcome(rows):
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE attended (appointment_status TEXT, outcome_code TEXT)')
        db.executemany('INSERT INTO attended VALUES (?, ?)', rows)
        return [row[0] for row in db.execute('SELECT '+expression()+' FROM attended')]


def test_retry_failure_and_success_are_distinct_attendance_outcomes():
    assert outcome([('failed','repeat_visit_needed'),('completed','repeat_visit_needed')]) == ['repeat_required','completed']


def test_successful_attendance_is_not_labeled_with_an_earlier_access_or_parts_failure():
    assert outcome([('completed','access_denied'),('completed','parts_missing')]) == ['completed','completed']


def test_failed_attendance_retains_recorded_reason_and_unknown_failure_is_incomplete():
    assert outcome([('failed','access_denied'),('failed','parts_missing'),('failed',None)]) == ['no_access','parts_missing','incomplete']
