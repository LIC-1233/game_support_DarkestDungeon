import sys
from pathlib import Path

sys.path.insert(0, ".")
from src.sync_tool.scanner import IdGenerator
from src.sync_tool.data import (
    ModSyncInfo2,
    MoModInfo,
    SourceModInfo,
    SyncEvent,
    SyncStatus,
    TransitionError,
    apply_event,
    sanitize_mod_name,
)


def make_task(status=SyncStatus.UPDATEABLE, source=True):
    mo = MoModInfo(
        path=Path("mods/X"), sync_status=status, name="X", timeupdated=100, id="123"
    )
    src = (
        SourceModInfo(path=Path("ws/123"), id="123", timeupdated=200)
        if source
        else None
    )
    return ModSyncInfo2(id="123", mo_info=mo, source_info=src)


# 1. SYNC_DONE → SYNCED 且取源时间戳
t = make_task()
apply_event(t, SyncEvent.SYNC_DONE)
assert t.mo_info.sync_status == SyncStatus.SYNCED
assert t.mo_info.timeupdated == 200

# 2. SYNC_FAILED → SYNCFAILED
apply_event(t, SyncEvent.SYNC_FAILED)
assert t.mo_info.sync_status == SyncStatus.SYNCFAILED

# 3. 无源时 MARK_SYNCED 报错,有源时成功
t_ns = make_task(source=False)
try:
    apply_event(t_ns, SyncEvent.MARK_SYNCED)
    assert False, "should raise"
except TransitionError as e:
    assert "源" in str(e)
t_ok = make_task()
apply_event(t_ok, SyncEvent.MARK_SYNCED)
assert t_ok.mo_info.sync_status == SyncStatus.SYNCED

# 4. UPGRADE_DONE 终态校验
t3 = make_task(status=SyncStatus.OUTDATED)
apply_event(t3, SyncEvent.UPGRADE_DONE, final_status=SyncStatus.UPDATEABLE)
assert t3.mo_info.sync_status == SyncStatus.UPDATEABLE
try:
    apply_event(t3, SyncEvent.UPGRADE_DONE, final_status=SyncStatus.SYNCABLE)
    assert False, "should raise"
except TransitionError:
    pass

# 5. 名称清理(非法字符逐个替换为 _,首尾空格与点去除)
assert sanitize_mod_name('a<b>:/c|?*"\\d e.') == "a_b___c_____d e"
assert sanitize_mod_name(None) == "Unnamed_Mod"

# 6. IdGenerator 跳号
gen = IdGenerator({0, 1, 3})
assert [gen.next(), gen.next()] == ["2", "4"]

print("SMOKE_OK")
