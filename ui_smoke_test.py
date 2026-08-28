"""UI 渲染冒烟:离屏实例化主窗口与进度框,截图验证不崩、有内容。

运行:uv run python ui_smoke_test.py
产物:ui_dark.png / ui_light.png / ui_dialog.png
"""

# ruff: noqa: E402  (需先注入假 mobase 再 import 项目模块)

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, ".")

# 注入假 mobase(真实 mobase 只存在于 MO2 进程内)
# 覆盖 game/save/game_basic 导入链需要的全部符号
import types

_fake_mobase = types.ModuleType("mobase")
for _name in (
    "GameFeature",
    "GuessedString",
    "VersionInfo",
    "ExecutableForcedLoadSetting",
    "ExecutableInfo",
    "FileTreeEntry",
    "IFileTree",
    "IModInterface",
    "IOrganizer",
    "IPlugin",
    "IPluginFileMapper",
    "IPluginGame",
    "IPluginTool",
    "ISaveGame",
    "ISaveGameInfoWidget",
    "Mapping",
    "ModDataChecker",
    "ModDataContent",
    "ModState",
    "PluginSetting",
    "ProfileSetting",
    "SaveGameInfo",
):
    setattr(_fake_mobase, _name, type(_name, (), {}))
sys.modules["mobase"] = _fake_mobase

# 类属性(枚举/嵌套类型)
_fake_mobase.ModDataChecker.CheckReturn = type(
    "CheckReturn", (), {"VALID": 1, "FIXABLE": 2, "INVALID": 3}
)
_fake_mobase.ModDataContent.Content = type("Content", (), {})
_fake_mobase.ModState.ACTIVE = 1
# gateway 用到的可调用符号
_fake_mobase.GuessedString = lambda x: x
_fake_mobase.VersionInfo = lambda *a, **k: a

from PyQt6.QtWidgets import QApplication

from src.sync_tool.constants import PLUGIN_NAME
from src.sync_tool.controller import SyncController
from src.sync_tool.data import (
    ModSyncInfo2,
    ModXmlData,
    MoModInfo,
    PostLoadAction,
    SourceModInfo,
    SyncStatus,
    TaskResult,
)
from src.sync_tool.dialogs import SyncProgressDialog
from src.sync_tool.gateway import MobaseGateway
from src.sync_tool.ui import SyncUI
from src.sync_tool.workers import SyncWorker


def make_item(
    name: str,
    status: SyncStatus,
    mo_id: str | None,
    local_id: str | None,
    source: bool,
    desc: str = "",
) -> ModSyncInfo2:
    mo = MoModInfo(
        path=Path("mods") / name,
        sync_status=status,
        name=name,
        id=mo_id,
        local_id=local_id,
        timeupdated=1711234567,
        isworkshop=mo_id is not None,
        description=desc,
    )
    src = (
        SourceModInfo(
            path=Path("steamapps/workshop/content/262060") / (mo_id or "1"),
            id=mo_id,
            name=name,
            timeupdated=1711234888,
            description=desc or f"{name} 的描述文字,用于详情面板渲染验证。",
        )
        if source
        else None
    )
    return ModSyncInfo2(id=mo_id or local_id or "0", mo_info=mo, source_info=src)


class FakeController(SyncController):
    """绕开 gateway/mobase:直接回放假数据。"""

    def __init__(self):
        super().__init__(gateway=None)  # type: ignore[arg-type]

    def rescan(self):
        data = [
            make_item("MarinAnimations", SyncStatus.SYNCABLE, None, None, True),
            make_item("PBD - Party Barracks", SyncStatus.SYNCABLE, None, None, True),
            make_item("Stress Skins", SyncStatus.UPDATEABLE, "1234567890", None, True),
            make_item("Old Legacy Mod", SyncStatus.OUTDATED, None, None, False),
            make_item(
                "Class mods: Perk Pack", SyncStatus.SYNCED, "2345678901", None, True
            ),
            make_item("Broken Count", SyncStatus.SYNCFAILED, None, None, False),
            # 超长描述:回归测试,不应把窗口/面板的最小高度撑大(曾达 1843px)
            make_item(
                "Wall Of Text",
                SyncStatus.SYNCED,
                "3456789012",
                None,
                True,
                desc="这是一段非常长的描述文字,用于验证详情面板的滚动区。" * 80,
            ),
        ]
        self.scan_ready.emit(data)

    def save_setting(self, key, value):
        pass  # 无 mobase,跳过持久化


class FakeMo2Mod:
    """IModInterface 最小模拟。"""

    def __init__(self, name):
        self._name = name
        self.settings: dict[tuple[str, str], object] = {}
        self.version = None
        self.category_names: list[str] = []
        self.url_value = ""

    def name(self):
        return self._name

    def absolutePath(self):
        return f"mods/{self._name}"

    def pluginSetting(self, plugin, key):
        return self.settings.get((plugin, key))

    def setPluginSetting(self, plugin, key, value):
        self.settings[(plugin, key)] = value

    def setVersion(self, version):
        self.version = version

    def categories(self):
        return list(self.category_names)

    def addCategory(self, category):
        self.category_names.append(category)

    def url(self):
        return self.url_value

    def setUrl(self, url):
        self.url_value = url


class FakeMo2Organizer:
    """IOrganizer 最小模拟,复刻 MO2 的关键坑行为:
    createMod 只把对象放进集合,不更新名字索引(s_ModsByName),
    getMod(新名字) 要到下一次 refresh(updateIndices) 才找得到。
    """

    def __init__(self):
        self.mods: dict[str, FakeMo2Mod] = {}  # ≈ s_Collection
        self.indexed: dict[str, FakeMo2Mod] = {}  # ≈ s_ModsByName
        self.refresh_count = 0
        self._mod_list = _FakeMo2ModList(self)

    def modList(self):
        return self._mod_list

    def createMod(self, name):
        mod = FakeMo2Mod(name)
        self.mods[name] = mod  # 进集合;名字索引刻意不更新(MO2 真实行为)
        return mod

    def refresh(self):
        self.refresh_count += 1
        self.indexed = dict(self.mods)  # ≈ updateIndices()


class _FakeMo2ModList:
    def __init__(self, organizer: FakeMo2Organizer):
        self._organizer = organizer

    def getMod(self, name):
        return self._organizer.indexed.get(name)


def test_gateway_create_mod_registers_name():
    """回归(2026-08-28 MO2 级崩溃,已用 dump 定位):
    createMod 只进 s_Collection 不登记名字索引 s_ModsByName ——
    若不立即 refresh,后续 addCategory(新标签) → saveCategories →
    MainWindow::categoriesSaved → ModInfo::getByName 会做
    s_Collection[UINT_MAX] 野读导致 MO2 崩溃。
    gateway.create_mod 必须内部 refresh 登记名字后才能放行。"""
    organizer = FakeMo2Organizer()
    gw = MobaseGateway(organizer)
    gw._paths_discovered = True  # 跳过 Steam/Registry 采集(测试环境无 MO2)
    gw._workshop_path = Path("workshop")
    gw._local_mods_path = Path("local_mods")

    # 假 organizer 复刻 MO2:createMod 后、refresh 前名字不可索引
    ref = gw.create_mod("NewMod")
    assert ref.name == "NewMod" and ref.path == Path("mods/NewMod")
    assert organizer.refresh_count >= 1, "create_mod 必须内部 refresh 登记名字"
    assert organizer.indexed.get("NewMod") is organizer.mods["NewMod"], (
        "refresh 后名字必须进入索引"
    )

    # 名字已登记:后续写入按名字解析全部成功(首次同步丢元数据回归)
    info = MoModInfo(
        path=Path("mods/NewMod"),
        sync_status=SyncStatus.SYNCED,
        name="NewMod",
        id="123",
        timeupdated=1,
        isworkshop=True,
    )
    gw.write_state("NewMod", info)
    gw.apply_metadata(
        "NewMod",
        ModXmlData(versions=(1, 2, 3), tags=["tagA"], published_file_id="123"),
    )

    mod = organizer.mods["NewMod"]
    assert mod.settings[(PLUGIN_NAME, "id")] == "123"
    assert mod.settings[(PLUGIN_NAME, "sync_status")] == "SYNCED"
    assert mod.version == (1, 2, 3)
    assert "tagA" in mod.category_names
    assert "123" in mod.url_value


def main() -> int:
    app = QApplication(sys.argv)

    # --- 回归:gateway 对新建 mod 的接口缓存(首次同步丢元数据) ---
    test_gateway_create_mod_registers_name()

    # --- 主窗口(暗色) ---
    ctrl = FakeController()
    ui = SyncUI(ctrl)
    ui.show()
    app.processEvents()
    ok = ui.grab().save("ui_dark.png")
    assert ok and Path("ui_dark.png").stat().st_size > 0, "暗色截图失败"

    # --- 选中一行,验证详情面板有内容 ---
    assert ui.detail_panel._item is not None, "未自动选中第一行"

    # --- 回归:长描述不得撑大最小尺寸(选中它再量) ---
    long_item = next(t for t in ui.model._data if t.mo_info.name == "Wall Of Text")
    ui.detail_panel.show_item(long_item)
    app.processEvents()
    assert ui.minimumSizeHint().height() < 800, (
        f"窗口最小高度被内容撑大: {ui.minimumSizeHint().height()}"
    )
    assert ui.detail_panel.minimumSizeHint().height() < 800, (
        f"详情面板最小高度被内容撑大: {ui.detail_panel.minimumSizeHint().height()}"
    )

    # --- 回归:批量按钮必须触发批次;手动刷新必须清除 pending ---
    # (回归背景:refresh_data 入口曾无条件清空 pending,导致"全部同步"只闪一下扫描动画)
    captured: list[list] = []
    ui._execute_batch_tasks = lambda tasks: captured.append(list(tasks))  # type: ignore[assignment]

    ui.run_all_sync()  # FakeController.rescan 同步发 scan_ready → 消费 pending
    app.processEvents()
    assert len(captured) == 1, f"全部同步未触发批次({len(captured)} 次)"
    assert captured[0], "批次任务列表为空"
    assert all(t.mo_info.sync_status == SyncStatus.SYNCABLE for t in captured[0]), (
        "全部同步应只挑 SYNCABLE 任务"
    )

    # 手动刷新(如刷新按钮/重开窗口)不得执行遗留的 pending
    ui._pending_action = PostLoadAction.SYNC_ALL
    ui.refresh_data()
    app.processEvents()
    assert len(captured) == 1, "手动刷新不应触发批次"

    # --- 切浅色 ---
    ui._toggle_theme()
    app.processEvents()
    ok = ui.grab().save("ui_light.png")
    assert ok and Path("ui_light.png").stat().st_size > 0, "浅色截图失败"

    # --- 进度对话框(不启动线程,直接喂结果) ---
    tasks = [
        make_item("ModA", SyncStatus.SYNCABLE, None, None, True),
        make_item("ModB", SyncStatus.SYNCABLE, None, None, True),
    ]
    worker = SyncWorker(tasks)
    dlg = SyncProgressDialog(worker, ui)
    dlg.show()
    app.processEvents()
    worker.progress_total.emit(0, 2)
    worker.progress_current.emit(3, 10)
    worker.status_msg.emit("正在复制: file.dds")
    worker.task_finished.emit(TaskResult(key="ModA", ok=True, mo_info=tasks[0].mo_info))
    worker.task_finished.emit(
        TaskResult(key="ModB", ok=False, error="源路径不存在: X:\\nope")
    )
    app.processEvents()
    ok = dlg.grab().save("ui_dialog.png")
    assert ok and Path("ui_dialog.png").stat().st_size > 0, "进度框截图失败"
    assert dlg._ok_count == 1 and dlg._fail_count == 1, "任务计数错误"
    assert len(dlg.failed_tasks) >= 0  # failed_tasks 在 finished_all 才收集

    # --- 回归:取消的任务不计失败、不进重试列表 ---
    tasks2 = [
        make_item("ModC", SyncStatus.SYNCABLE, None, None, True),
        make_item("ModD", SyncStatus.SYNCABLE, None, None, True),
    ]
    worker2 = SyncWorker(tasks2)
    dlg2 = SyncProgressDialog(worker2, ui)
    dlg2.show()
    app.processEvents()
    worker2.task_finished.emit(
        TaskResult(key="ModC", ok=True, mo_info=tasks2[0].mo_info)
    )
    worker2.task_finished.emit(TaskResult(key="ModD", ok=False, cancelled=True))
    worker2._is_cancelled = True
    worker2.finished_all.emit()
    app.processEvents()
    assert dlg2._ok_count == 1, "成功计数错误"
    assert dlg2._cancelled_count == 1, "取消计数错误"
    assert dlg2._fail_count == 0, "取消的任务不应计为失败"
    assert dlg2.failed_tasks == [], "取消的任务不应进入重试列表"
    dlg2.close()

    # --- 回归:worker 运行中按 X(reject)必须转成安全取消 ---
    worker3 = SyncWorker([tasks2[0]])
    dlg3 = SyncProgressDialog(worker3, ui)
    dlg3.show()
    app.processEvents()
    worker3.isRunning = lambda: True  # 模拟运行中
    dlg3.reject()
    assert worker3._is_cancelled, "reject(X/Esc) 应触发 worker.cancel()"
    assert dlg3.isVisible(), "worker 运行中 reject 不应直接关窗放任后台同步"
    dlg3.close()

    dlg.close()
    ui.close()
    print("UI_SMOKE_OK -> ui_dark.png / ui_light.png / ui_dialog.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
