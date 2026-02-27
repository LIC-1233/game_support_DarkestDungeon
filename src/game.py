import threading
from pathlib import Path

import mobase
import psutil

from .game_basic import DarkestDungeonGameBasic
from .mod_data_checker import DarkestDungeonModDataChecker
from .mod_data_content import DarkestDungeonModDataContent
from .save import DarkestDungeonSaveGameInfo
from .scanner.scanner import ModFileScanner
from .utils.instance_manager import managed
from .utils.json_merger import JsonMerger
from .utils.logger import LogTimer, logger


@managed
class DarkestDungeonGame(DarkestDungeonGameBasic, mobase.IPluginFileMapper):
    overwrite_path: Path

    def __init__(self):
        super().__init__()
        mobase.IPluginFileMapper.__init__(self)

    def init(self, organizer: mobase.IOrganizer) -> bool:
        self._organizer = organizer
        self.json_merger = JsonMerger()
        self._register_feature(DarkestDungeonSaveGameInfo(self))
        self._register_feature(DarkestDungeonModDataContent(self._organizer.modsPath()))
        self._register_feature(DarkestDungeonModDataChecker())
        organizer.onAboutToRun(self.prerun_check)
        self.overwrite_path = Path(self._organizer.overwritePath())
        self.mod_path = Path(self._organizer.modsPath())
        self.scanner = ModFileScanner(self.mod_path, self.overwrite_path)
        self.start_background_services()

        return True

    def start_background_services(self):
        # 1. 启动后台全量扫描
        scan_thread = threading.Thread(
            target=self._background_initial_scan, daemon=True
        )
        scan_thread.start()

    @LogTimer("Initial background file scan")
    def _background_initial_scan(self):
        """
        后台扫描：直接按 MOD 文件夹分组存储
        """
        if self.scanner.scan_tsk():
            pass
        else:
            self.scanner.scan_mod_os()
        self.scanner._start_watchdog()

    def get_ordered_activated_mod_names(self) -> list[str]:
        mod_names = []
        for i in self._organizer.modList().allModsByProfilePriority():
            if self._organizer.modList().state(i) & mobase.ModState.ACTIVE:
                mod_names.append(i)
        logger.debug(f"Ordered activated mod names: {len(mod_names)}")
        return mod_names

    def prerun_check(self, file: str, location, arguments: str) -> bool:
        def is_steam_runing() -> bool:
            for pid in psutil.pids():
                try:
                    if psutil.Process(pid).name() == "steam.exe":
                        return True
                except Exception:
                    pass
            return False

        if (
            Path(file).name == "darkest.exe"
            and Path(file).parent.parent.name == "_windows"
        ):
            if not is_steam_runing():
                raise OSError(
                    "Steam 没有运行！ 先运行Steam！\nSteam is not running! RUN STEAM FIRST!"
                )
            if "-skipvalidation" not in arguments.split(" "):
                raise OSError(
                    "启动参数缺少 -skipvalidation 参数！\nMissing -skipvalidation parameter in launch parameters!"
                )
        return True

    def mappings(self) -> list[mobase.Mapping]:
        # 确保初始扫描已完成
        from .mapper import Mapper

        if not self.scanner._scan_complete_event.is_set():
            logger.info("Waiting for initial file scan to complete...")
            self.scanner._scan_complete_event.wait(timeout=30)  # 最多等30秒
        mapper = Mapper(self)
        return mapper.mapping()

    def __del__(self):
        if self.scanner.observer:
            self.scanner.observer.stop()
            self.scanner.observer.join()


DarkestDungeonGame.setup()
