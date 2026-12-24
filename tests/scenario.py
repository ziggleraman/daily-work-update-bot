"""A small, fully predictable week used to check report numbers by hand.

Today = Thursday 10 Dec 2026. People: Ann, Bob, Cy (+ inactive Dee, manager Max).
  updates : Ann 4, 7, 8, 9, 10 Dec (+ Saturday 5th) | Bob 7th (blocker), 9th | Cy 4th (blocker)
  tasks   : t1 Ann 40% on 7th, done on 8th 12:00 UTC | t4 Bob done on 8th 23:30 UTC (= 9th in Asia/Kolkata)
            t2 Bob 50% on 9th (open)                 | t3 Cy due 5th, never started (open, overdue)
  blockers: Bob's from the 7th still open | Cy's from the 4th resolved on the 8th
"""
from datetime import date, datetime, time

from core import clock

TODAY = date(2026, 12, 10)
START = date(2026, 12, 7)


def at(day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime.combine(date(2026, 12, day), time(hour, minute))


def build(store):
    try:
        clock.set_now(at(1))
        store.upsert_employee("UMAX0001", "Max Manager", is_manager=True)
        for emp_id, name in (("UANN0001", "Ann"), ("UBOB0001", "Bob"), ("UCY00001", "Cy"), ("UDEE0001", "Dee")):
            store.upsert_employee(emp_id, name, team="Platform")
        store.set_active("UDEE0001", False)
        store.create_project("Alpha", "")
        t1 = store.create_assignment("UANN0001", "Task one", 1, "", date(2026, 12, 20), "high", "UMAX0001")
        t2 = store.create_assignment("UBOB0001", "Task two", 1, "", date(2026, 12, 20), "medium", "UMAX0001")
        t3 = store.create_assignment("UCY00001", "Task three", 1, "", date(2026, 12, 5), "high", "UMAX0001")
        t4 = store.create_assignment("UBOB0001", "Task four", 1, "", None, "low", "UMAX0001")

        for day, who, blocker in ((4, "UANN0001", ""), (4, "UCY00001", "Needs VPN access"), (5, "UANN0001", "")):
            clock.set_now(at(day))
            store.save_update(who, date(2026, 12, day), "worked on things", "more work", [], blocker, "high" if blocker else "")
        for day in (7, 8, 9, 10):
            clock.set_now(at(day, 8))
            store.save_update("UANN0001", date(2026, 12, day), "worked on things", "more work", [t1.id])
        clock.set_now(at(7, 9))
        store.save_update("UBOB0001", date(2026, 12, 7), "worked on things", "more work", [], "Waiting for access", "medium")
        clock.set_now(at(9, 9))
        store.save_update("UBOB0001", date(2026, 12, 9), "worked on things", "more work", [t2.id])

        clock.set_now(at(7)); store.update_assignment(t1.id, progress=40, by="UANN0001")
        clock.set_now(at(8)); store.update_assignment(t1.id, progress=100, by="UANN0001")
        for b in store.list_blockers():
            if b.employee_id == "UCY00001":
                store.resolve_blocker(b.id, "UMAX0001")                       # resolved 8 Dec 12:00 -> 4 days after 4 Dec
        clock.set_now(at(8, 23, 30)); store.update_assignment(t4.id, status="done", by="UBOB0001")
        clock.set_now(at(9)); store.update_assignment(t2.id, progress=50, by="UBOB0001")
    finally:
        clock.set_now(None)
    return store
