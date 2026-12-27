# -*- coding: utf-8 -*-
"""الدور على المعالج: اللي ينتظره المستخدم (نسخ سطر، صفحة قدامه) يمشي أول، وقراءة الخلفية توقف له.

- `with first():` شغل المستخدم ينتظره الحين (COPY = نسخ، SEEN = الصفحة اللي قدامه). خيوطه الفرعية تاخذ
  نفس الأولوية بـ `keep(fn)`.
- `give_way()`: تنادى قبل كل قراءة Tesseract أو ورقة. خيط الخلفية ينتظر لين يخلص شغل المستخدم."""
import contextlib
import os
import threading
import time

_me = threading.local()
_cond = threading.Condition()
_active = [0, 0, 0]                             # كم شغل ماشي بكل درجة
SEEN, COPY = 1, 2
LAST_USE = 0.0                                   # آخر فتح ملف: قراءة الخلفية تنتظر لين يهدأ


@contextlib.contextmanager
def first(level=COPY):
    before = getattr(_me, "level", 0)
    _me.level = max(before, level)
    with _cond:
        _active[level] += 1
    try:
        yield
    finally:
        _me.level = before
        with _cond:
            _active[level] -= 1
            _cond.notify_all()


def keep(fn):
    """نفس أولوية الخيط اللي طلب، لخيوط ThreadPoolExecutor."""
    mine = getattr(_me, "level", 0)

    def run(*a, **k):
        _me.level = mine
        return fn(*a, **k)
    return run


def give_way(limit=20.0):
    mine = getattr(_me, "level", 0)
    if not any(_active[mine + 1:]):
        return
    end = time.monotonic() + limit                # ما نعلق للأبد لو صار شي
    with _cond:
        while any(_active[mine + 1:]) and time.monotonic() < end:
            _cond.wait(0.5)


def workers(n):
    """كم خيط: النسخ ياخذ راحته، والخلفية تخلي نص المعالج للمستخدم."""
    cpu = os.cpu_count() or 2
    return n if getattr(_me, "level", 0) >= COPY else max(1, min(n, cpu // 2))


def used():
    global LAST_USE
    LAST_USE = time.monotonic()


def wait_quiet(quiet=1.5, limit=15.0):
    """قراءة كل الصفحات بالخلفية تبدأ بعد ما تهدأ الفتحات (كم ملف مع بعض)."""
    end = time.monotonic() + limit
    while time.monotonic() < end and time.monotonic() - LAST_USE < quiet:
        time.sleep(0.1)
