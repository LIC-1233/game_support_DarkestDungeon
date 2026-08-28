# mobase 线程安全交互手册

> 依据 MO2 源码逐条验证(2026-08-28):
> `modorganizer` / `modorganizer-plugin_python` / `modorganizer-uibase`
> (本地路径 `F:\Projects\Claude\game_support_DarkestDungeon\`)
> 并在 PyQt6 6.7.0 下实测验证了信号/GIL 行为。
> 本手册是 sync_tool 重构的线程规则基线。

## 1. 运行时架构(事实基础)

Python 插件运行在 **MO2 进程内嵌的 CPython 解释器**里:

1. **解释器单例,GIL 全局唯一**(`plugin_python/src/runner/pythonrunner.cpp:64-157`):
   初始化后立即 `PyEval_SaveThread()` 释放 GIL。GIL 是进程级的——
   你的 worker 线程卡死会冻结**所有** Python 插件。
2. **mobase 绑定不释放 GIL**:整个 `mobase/` 绑定目录没有任何
   `gil_scoped_release` / `call_guard`。含义:**每次 mobase C++ 调用全程持有 GIL**。
   后台线程调一次 `organizer.refresh()`(全盘重扫),期间所有 Python 线程
   (包括主线程里你的 UI 代码)冻结。
3. **所有 mobase 对象都是"裸借用"**:`IModInterface` / `IOrganizer` / `IModList`
   绑定全部是 `return_value_policy::reference`(`basic_classes.cpp:509,584,585,655`)。
   Python 侧不延长 C++ 生命周期。`getMod()` 返回全局注册表里 `shared_ptr` 的裸指针。
   **refresh 或卸载后它就是悬垂指针,Python 不知情**。
4. **C++ → Python 的两条通道都要抢 GIL**:
   - 插件虚函数 trampoline(`pyplugins.h` 的 `PYBIND11_OVERRIDE`)在 MO2 主线程
     调用 `display()` / `mappings()` / `init()` 时 `gil_scoped_acquire`;
   - 注册的回调(`onAboutToRun` / `onModInstalled` / `onModStateChanged`…)被
     `pybind11-utils/functional.h:101-110` 的 `func_wrapper` 包装,
     **在 MO2 发起调用的那个 C++ 线程上** `gil_scoped_acquire` 后执行——
     回调不在你的线程,也没有 Qt 事件循环语义。
5. **插件拿到的 organizer 是 `OrganizerProxy` 纯转发**(`organizerproxy.cpp`):
   没有任何线程编组。"必须在主线程"不是被 API 强制的,而是被底层实现
   (对话框/Qt 模型/QSettings)要求的——**违反了不会立刻报错,
   而是在随机时刻崩溃**。
6. **MO2 自己的后台线程**:目录刷新跑在专用 QThread(`organizercore.cpp:147-148`),
   `ModInfo::updateFromDisc` 内部多线程扫盘。即使你在主线程调用,
   refresh 内部也是异步的。

## 2. 三条铁律

> **铁律一(主线程)**:所有 mobase 调用只在主线程。唯一例外:注册表
> **查找类**只读调用(`getMod`/`allMods`)在 C++ 层有 `s_Mutex` 保护
> (`modinfo.cpp:87-190`),数据竞争安全——但返回的对象仍是主线程资产,不许跨线程碰。
>
> **铁律二(借用)**:主线程把 mobase 状态**快照成纯 Python 数据**
> (str/Path/dataclass)再交给后台;后台结果也只传纯数据回主线程。
> 绝不把 `IModInterface` 传过线程边界、绝不跨 refresh 持有。
>
> **铁律三(GIL)**:后台线程要么做纯文件 IO(shutil/rglob 在系统调用处释放 GIL),
> 要么做短纯计算。任何 mobase 调用、任何长循环都不许在后台。

## 3. 逐 API 判定表

| API | 判定 | 源码依据 |
|---|---|---|
| `modsPath()` / `overwritePath()` / `basePath()` 等纯路径 | 主线程习惯调用;值不变,读一次缓存 | `organizerproxy.cpp:126` |
| `modList().allMods()` | ⚠️ 弱线程安全:注册表有锁,但 `getNumMods`+`getByIndex` 分次加锁有 TOCTOU;`getByIndex` 无效索引**抛 MyException** | `modlist.cpp` / `modinfo.cpp:155-162` |
| `modList().getMod(name)` | ⚠️ 查找本身有锁;未找到返回 `None`(必须判空);返回对象仅主线程可用 | `modlist.cpp` getMod |
| `mod.pluginSetting(k)` | 主线程。读内存 map(构造时从 meta.ini 载入);`pluginSettings(plugin)` 可一次读整组 | `modinforegular.cpp` |
| `mod.setPluginSetting(k,v)` | **仅主线程**:改内存 map → **立即 `saveMeta()` 同步写 meta.ini** → 可 emit `modDetailsUpdated`(连着 Qt 视图) | `modinforegular.cpp:1005-1011` |
| `mod.setVersion(v)` | 主线程;**只标脏不落盘**(`modinforegular.cpp:548-552`),靠下一次任意 `saveMeta()` 捎带写盘 | |
| `mod.addCategory(c)` | **仅主线程**:走全局 `CategoryFactory` 单例(必要时**新建分类**)→ `setCategory` → 模型 notify | `modinfo.cpp:495-505` |
| `mod.setUrl(url)` | 主线程,同 setVersion 标脏模式 | |
| `organizer.pluginSetting/setPluginSetting`(全局) | **仅主线程**:共享 QSettings 写 ini + emit 信号;**插件名未注册直接抛 MyException** | `settings.cpp:1469-1484` |
| `organizer.createMod(name)` | **仅主线程,重灾区**:`testOverwrite` 循环弹 `QueryOverwriteDialog`(覆盖/合并/备份)+ `QInputDialog` 改名 + REPLACE 时 `shellDelete`(系统删除进度框);还写全新 meta.ini | `organizercore.cpp:704-725`, `installationmanager.cpp` testOverwrite |
| `organizer.refresh()` | **仅主线程**:`writeModlistNow` → `updateModInfoFromDisc`(**全 mods 目录重扫**)→ `ModList::notifyChange(-1)`(**QAbstractItemModel::dataChanged,非 GUI 线程发出 = 未定义行为**)→ 异步目录刷新。**昂贵:每次等于全量重扫** | `organizercore.cpp:1278-1293` |
| `organizer.installMod(...)` | 仅主线程(完整安装 UI 流程) | |
| `organizer.onAboutToRun(cb)` | 注册本身任意线程均可,但 **cb 在主线程同步执行**(`beforeRun`,点"运行"时) | `organizercore.cpp:2021` |
| `organizer.onFinishedRun(cb)` | cb 在主线程(afterRun) | `processrunner.cpp:914` |
| `IPluginFileMapper.mappings()` | MO2 在主线程同步调用(构建 USVFS 映射时);在这里阻塞 = 阻塞主线程,是允许但需自知的 | `organizercore.cpp:2149` |
| `IPluginTool.display()` / `init()` | MO2 主线程调用 | mainwindow / plugincontainer |
| `modList().onModInstalled(cb)` 等 | cb 在 MO2 发信号的线程执行(通常主线程),持 GIL,**必须快** | `functional.h:101-110` |

## 4. 安全交互模式

### 模式 A:主线程快照 → 后台纯 IO → 信号回传(扫描类)

```
主线程:  把 mobase 状态拍成 ScanContext(纯 dataclass: str/Path/int)
后台QThread: 只碰文件系统 + 纯 Python 计算,不 import 不碰 mobase
信号(AutoConnection) → 主线程槽接收纯数据列表
```

### 模式 B:worker → 主线程同步 RPC(执行类)

worker 需要主线程做 `createMod`/写设置时:

```python
# worker (QThread)
self.request_create_mod.emit(ctx)        # BlockingQueuedConnection
# 此时: emit 内部已释放 GIL 并阻塞等待
# 主线程槽跑 Python + mobase,回填 ctx 后 worker 才继续
```

**实测验证**(PyQt6 6.7.0):PyQt 的 `emit()` 会释放 GIL,所以 worker 阻塞在
BlockingQueuedConnection 期间主线程 Python 槽可以执行——**这个模式成立**。前提:

1. **主线程必须活着的事件循环**。模态对话框的 `exec()` 自带事件循环 ✅;
   裸 `worker.wait()` 不处理事件 ❌。
2. **worker 对象必须活到 emit 返回**。Python 侧丢引用 → QThread 被 GC →
   "Destroyed while thread is still running" 硬崩。
3. 信号必须定义在 QObject/QThread 上且连接类型显式 `BlockingQueuedConnection`;
   双方不得同线程。
4. 回传参数只许纯数据(如 `ModCreationContext` 在主线程回填 `created_path/
   created_name` 字符串、不回传 C++ 对象)。

### 模式 C:MO2 → 你的回调

`mappings()` / `onAboutToRun` / `display()` 都在**主线程、持有 GIL** 进入你的代码。守则:

- 回调里可以随便调 mobase(你本来就在主线程);
- **不要在回调里等待自己的后台线程完成**(如 `thread.join()` / `wait()`):
  worker 若正阻塞在 BlockingQueuedConnection 等你,互等死锁;
- 长活(如 30s 扫描等待)会阻塞 MO2 启动游戏——`mappings()` 场景下用户已点
  "运行",可接受,但要设超时。

### 禁止清单

| 禁止 | 后果 |
|---|---|
| 后台线程调任何 mobase 写操作 | 数据竞争 / meta.ini 撕裂 / 模型信号非 GUI 线程发出 |
| 后台线程调 `createMod`/`refresh`/`installMod` | 非主线程弹模态对话框 → 崩溃;refresh 长持 GIL → 全部 Python 冻结 |
| 跨 refresh 持有 `IModInterface`(存进后台任务/缓存) | 悬垂指针,随机崩溃 |
| 主线程 `worker.wait()` 而 worker 可能阻塞在 Blocking emit | 死锁(主线程不处理 metacall 事件) |
| 后台线程注册的回调里碰 UI/mobase | 回调线程 = MO2 发信号的线程,不可控 |
| 用 `QThreadPool.globalInstance()` | 与 MO2 自己的 C++ 任务共享,互相饿死;建自己的实例 |
| 长纯 Python 循环放后台还不让出 GIL | 主线程 trampoline 等不到 GIL,MO2 UI 卡 |

## 5. 已知 MO2 坑(实机踩过)

### 坑 1:createMod 之后必须立即 refresh,否则 MO2 随机崩溃(2026-08-28 dump 定位)

- **源码**:`ModInfo::createFrom`(`modinfo.cpp:85`)只把新 ModInfo 放进
  `s_Collection`,**不更新名字索引 `s_ModsByName`**;索引只在 `updateIndices()`
  里重建,而它只被 `updateFromDisc`(即 `organizer.refresh()`)调用。
- **轻度症状**:createMod 后立刻 `getMod(名字)` 返回 None → 首次同步的 mod
  元数据全部静默丢失(接口缓存方案可解决到这一层)。
- **重度症状(MO2 级崩溃,接口缓存救不了)**:
  ```
  mod.addCategory(新标签)
  → CategoryFactory::addCategory → saveCategories()        [categories.cpp]
  → emit categoriesSaved()                                 [categories.cpp:230]
  → MainWindow::categoriesSaved()                          [mainwindow.cpp:459 直连]
  → for (name : modList()->allMods())                      [含刚建的 mod!]
     → ModInfo::getByName(name)                            [modinfo.cpp:165]
        → s_Collection[ModInfo::getIndex(name)]            [未知名 → UINT_MAX]
        → s_Collection[4294967295] 野读 → 崩溃             [无任何越界检查]
  ```
  崩溃的"随机性"来自:仅当 mod 带来**尚不存在的新分类标签**时才会触发
  `saveCategories`;标签都是旧的则 `getCategoryID` 直接命中,相安无事。
- **对策(唯一)**:createMod 后**立即** `organizer.refresh()`(在同一个
  RPC 处理器内、返回事件循环之前),让 `updateIndices` 登记名字。实测
  30 个 mod 的实例 updateFromDisc 约 44ms,每个新 mod 一次完全可接受。
  ~~缓存 createMod 返回的接口~~:能解决 getMod 找不到,但完全挡不住上面
  这条信号级联,已被实测否决。
- 同族坑:刚创建的 ModInfo 读到的 nexusId 是 meta.ini 里的占位值
  (modid=0),不要立即信它。

## 6. 对 sync_tool 现有代码的裁定

| 现状 | 裁定 |
|---|---|
| `ScanContext` 主线程快照 + `ScanHelper` 纯后台 | ✅ 模式 A 标准实现 |
| `ModCreationContext` 主线程回填字符串,worker 不碰 C++ 对象 | ✅ 模式 B 关键点全对 |
| 四个 `request_*` 信号 BlockingQueuedConnection | ✅ 实测可行 |
| `on_cancel` 不 `wait()`,靠 `finished_all` 关窗 | ✅ 正确避开了死锁 |
| `setVersion` 在 `save_settings` 之前执行 | ✅ 巧但正确:`setVersion` 只标脏,随后 `setPluginSetting`→`saveMeta()` 把 version 一起写盘——**顺序反了会丢 version** |
| `create_mod` 内部 createMod 后立即 refresh | ✅ 强制要求(坑 1),曾经以为可省(N+1 优化),dump 证明不能省 |
| `ui.py` 直接 `self.loader = DataLoader(...)` 重赋值 | ❌ 旧 QThread 若还在跑,Python 引用被 GC → 硬崩 |
| `SyncTableModel._data` 与 `SyncWorker.tasks` 共享同一批 `ModSyncInfo2` 可变对象 | ⚠️ Python 层竞态;靠模态进度框侥幸成立 |
| `game.py` mappings() 里等扫描 30s | ✅ 合规(本来就在主线程同步上下文),有超时 |
| workers 后台 `find_workshop_data` 解析 vdf | ✅ 纯文件解析,无 mobase |

## 7. 重构准则(浓缩版)

1. **一个门面**:所有 mobase 调用收敛到一个只在主线程实例化的类(Gateway)。
   worker 的每个信号对应门面的一个方法,信号参数/返回只走纯数据。
2. **快照边界**:进后台前,一切 mobase 派生数据都已冻结成 dataclass;
   后台产出也只是 dataclass,由主线程"提交"回 mobase。
3. **refresh 节流**:批量操作结束调一次;单 mod 后的 UI 更新自己刷表格,不刷 MO2。
4. **QThread 生命周期**:持有引用直到 `finished`;旧扫描线程保留引用并断连信号,
   勿 GC 在跑的线程。
5. **回调保持短平快**,需要重活就转投自己的线程池,通过 queued signal 回主线程。
