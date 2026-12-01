# 本项目基于 xiaoe_ui 框架 —— 动手前先比对，别先写

框架解决过的大部分问题，你想写的这份代码里**多半已经有了**。
下面的表是入口清单，不是手册；细节在**框架包里自带的那几份文档**，
**真相以 `.venv/Lib/site-packages/xiaoe_ui/` 里装的那一版为准**（源码和文档都在里面）：

```
.venv/Lib/site-packages/xiaoe_ui/docs/    ← 文档就在包内，版本天然对齐
├─ 使用手册.md      教程：窗口 / 主题 / 热键 / 配置 / 平台 / 打包
├─ API参考.md       全部接口签名 / 参数表 / 异常表 / 线程模型
├─ 已知行为与设计意图.md  「看着像 bug 其实是设计」
├─ 组件分层规范.md   L1 / L2 / L3 怎么选
└─ 更新日志.md      改了什么、兼不兼容（**升级前看，平时别读**）
```

**别把这几份玩意儿拷进项目仓库。** 拷的那一刻是对的、之后只错不会自己更新。
要读就读 `.venv` 里那份。

---

## ① 动手前 30 秒（做一次，别跳）

要写**新控件 / 新工具函数 / 新的读写盘逻辑 / 新的通知路径**之前：

**第一步：先读 demo 源码。** 目录 `.venv/Lib/site-packages/xiaoe_ui/demo/`，
每页一个 `build(page)`，**文件名 ⇄ 功能名一一对应**：

| 我要做 | 读这个 |
|---|---|
| 配置项 / 双绑 / 各类控件 | `widgets_demo.py` |
| **同键多控件**（十多组现成例子） | `sync_demo.py` |
| 不绑配置、纯 callback | `callback_demo.py` |
| 子进程配置同步 | `multiproc_demo.py` |
| 热键声明 + 设置页 | `app_keys.py`、`key_demo.py` |
| 窗口类型 / 对话框 | `main_win_demo.py`、`dialog_demo.py` |
| 穿透 / 悬浮绘制 / 公告 / 加载 | `click_through_demo.py`、`overlay_demo.py`、`notice_win_demo.py`、`loading_demo.py` |
| 通知 / 日志 / 错误日志 | `notify_demo.py`、`log_demo.py`、`error_log_demo.py` |
| 主题 / 登录 / 单实例 | `theme_demo.py`、`login_demo.py`、`single_instance_demo.py` |
| **完整装配**（主窗口 + 侧栏 + 生命期 / 配置声明） | `app.py`、`__init__.py`、`_demo_configs.py` |

这些是**框架自己给自己的使用样例**，不是用户项目代码 —— **照抄它的写法就是框架的写法**。

**第二步：再读最接近的那个实现**（源码目录，按上表对应的 import 找进去）。
和你要写的比：**它的好在哪、差在哪**。**它更好 → 用它，或继承它改一处；
它真不够 → 进 ②，然后继续写，不要停下来等。**

这一步的目的不是"禁止自己写"，是**别在不知道有更好的做法之前就动手**。

## ② 发现自己必须绕开框架时（不算犯错，但要记账）

框架有缺口是常态，自己补没毛病。绕的时候守三条：

- **绕法集中在一个模块**（像 `preset_combo.py`、`core/dialog.py` 那样一处一个文件）；
- **不要散落在业务代码里** —— 散开之后下一个人接不上；
- **往 `docs/FRAMEWORK_GAPS.md` 追加一条**：缺什么 / 哪几个现场 / 我怎么绕的 / 版本号。

那份清单会攒成按命中频次排序的框架待办。**补上之后把该条改成 closed，并顺手删掉绕法** ——
不然缺口清单会烂成"常规改动说明"，后人照着已经不成立的缺口再绕一遍。

---

## ③ 配置：一个 `config/` 包

**配置的定义改为一个 `config/` 包**，一个模块一个配置对象对应自动生成的各自一个 json，
`config/__init__.py` 统一导出。期望的最终形态：

```
config/
├─ __init__.py      统一导出：把下面所有 Keys / Bridge / cfg 集中 re-export
├─ base.py          基础设施：CFG_DIR / cfg_path、异常兜底、主题引擎、缓存与输出目录。
│                   **不含任何业务键**
├─ app.py           应用级：窗口几何、跳过版本 —— 跟具体功能无关的那些
├─ runtime.py       运行时状态，纯内存（ConfigMemoryBridge）：进度、状态文字、脏标记。也可以按功能域细分xxx_runtime.py
└─ <功能域>.py      一个功能域一个文件：audio / library / playback / instrument / …
```

**每个文件都是同样的三段**：

```python
class AudioKeys(ConfigKeysBase):              # ① 声明：键名 + 默认值 + 类型 + title/desc/options
    volume = IntField(default=80, range=(0, 100), step=1)

class AudioBridge(ConfigBridge, AudioKeys):   # ② 桥
    ...

audio_cfg = AudioBridge(cfg_path("audio"))    # ③ 实例
```

`__init__.py` 只做 re-export，不写逻辑 —— 业务代码统一 `from config import audio_cfg`，
不去 import 子模块。

**新键放哪个文件**：

- 跟具体功能无关 → `app.py`（窗口几何、版本跳过、通用开关）
- 界面要显示、但高频变化不该写盘 → `runtime.py`（见 ④）
- 某个功能的参数 → 跟这个功能同名的那个文件
- 说不清属于谁 → 先放最贴近功能的那个。**`app.py` 不是垃圾桶**

**新增一个功能域**：建 `config/<名字>.py` → 在 `__init__.py` 补一行 import 和 `__all__`。
不要图省事把新键塞进已有的文件。
单功能小工具不必拆包，一个 `app_config.py` 就够。

**然后是同一个问题里另一半 —— 这个值该用什么后端**（同一个文件里的不同键，后端可以不同）：

| 我要做 | 用 |
|---|---|
| 声明键名 / 默认值 / 类型（只写这一处） | `ConfigKeysBase` 子类：`IntField(default=50, range=(0,100), step=1)`，`title` / `desc` / `options` 也写在这 |
| **默认值来自运行时**（主题 / 热键） | `ConfigBridge(path, default_config=engine.get_defaults())`。声明不了类属性 —— **这是正当路径，不是退路** |
| 值要重启还在 | `ConfigBridge(cfg_path("app"))` —— 桥本身即配置对象，不是外壳 |
| 值只在内存里 | `ConfigMemoryBridge`（同一份声明，只换基类） |
| 现造一份临时配置 | `AppBridge.memory({...})` / `ConfigBridge.memory({...})` |
| 子进程要读同一份 | `ConfigInChildProcessPipe(set_q, get_q)` |
| 读 | `cfg.speed.get()` ≡ `cfg.get("speed")`；整份 `cfg.get("all")` |
| 写 | `cfg.speed.set(80)` —— 落盘 + 发通知 + 刷界面，一次到位 |
| 回默认值 | `cfg.speed.reset()`（控件那个「重置」按钮内部就是它） |
| 键可能不存在 | `value_or(cfg, "key", 默认)`，别 `try/except` 吞成 None |
| 配置目录 | `app_config_dir()` + `cfg_path(stem)`，**绝不写相对路径** |
| 升级换默认值 | `configupdate_config(key, last_value=...)` |
| 只关心一个键 | `cfg.on("key", cb)` ≡ `cfg.键.on(cb)`，签名 `cb(value)` |

**键名运行时才凑得出来就不声明。** 主题变量、热键表、`步骤|标签` 这种生成键，
给一份 dict 就够 —— `ConfigBridge(cfg_path("theme"), default_config=engine.get_defaults())`
和 `ConfigBridge.memory({...})` 都是这个形状：

- **照常可用**：落盘 / 合并写盘 / 原子写 / 广播 / `reset` / `on` / `value_changed` /
  三个后端等价 —— 全在配置对象上，跟声明没关系
- **换成 `cfg.get("键")`**：点操作来自类上的 `DEFAULTS`，dict 没有这一层。
  `item("键").field` 给 `None`、`.dyn_meta` 抛 `AttributeError`
- **没有规整**：超范围不夹、选项不认不退默认、类型不对不抛。要这些就在类里声明 Field，
  再拿 `default_config` 喂运行时那份默认值 —— **两者自由组合，不冲突**
- **`default(30)` 也是这样**：它运行时就是个裸值，不进 `FIELDS`，规整/`.field`/`.dyn_meta`
  全没有。真需要就换对应的字段类
- **默认值三选一，选中的那一份独占**：给了回调（且 `init_use_callback=True`）就用回调的
  返回值；否则给了 `default_config`（**空 dict 也算给了**）就用它；都没有才用类声明的
  `DEFAULTS`。选了哪一层，另外两层**整份不参与**，没有隐式合并。三个后端同一条规则
- **子进程那份也要挂同一份声明**（`ConfigInChildProcessPipe, AppKeys`）。规整是按实例
  自己类上的 `FIELDS` 做的 —— 子进程没挂就本地先存原值、等广播回来才纠正

**写盘 / 并发 / 加载这三件事别自己实现。** JSON 读写、临时文件、锁、重试、目录重读
全在 `xiaoe_config_manager` 里：`_atomic_write`（`mkstemp` + 唯一临时名 + Windows
`PermissionError` 重试）、`save_delay`（默认 0.5s 合并写盘）、`config_lock`（`RLock`，
copy-on-write 内存副本）、构造时就读盘并补缺。**桥只是它的子类，没有第二层能插进去** ——
你正在写 `json.dump` / `.tmp` / `os.replace` / `threading.RLock` / 手动重读目录，
那就是在重复造轮子。

**三个后端对外等价，内部不同。** `Config`（内存 + 延迟落盘）、`ConfigMemory`（纯内存）、
`ConfigInChildProcessPipe`（子进程缓存 / 主进程广播）三者的 `get / set / reset / on / off /
value_changed / off_value_changed` 的**语义、异常、深拷贝、派发次数完全一致**：
缺键都 `KeyError`，读写都深拷贝，`reset` 都回到构造那一刻的默认值。
**差别只有"值存在哪、落不落盘、跨不跨进程"** —— 迁移只换基类，业务代码一行不改。
**写代码时不要按后端分叉。**

**通知条件是「动过」，不是「值变了」。** `set` 一个和当前相同的值照样派发；
`reset("all")` 时没变的键也照发。回调有重活就自己比，别指望框架去重。

**选项/范围这些东西如果是运行时才知道的，别再自己塞一遍。** 把槽位写成 Field，
它就成了一个普通配置项 —— 能落盘、能广播、子进程也读得到：

```python
device = ChoiceField(default="跟随系统",
                     options=ListField(default=["跟随系统"], item=TextField()))
gain   = IntField(default=50, range=RangeField(default=(0, 100)), step=1,
                  unit=TextField(default="%"))
```

**读写一律从键句柄上取那个槽位**：

```python
cfg.device.dyn_meta.options.set(扫描结果)     # 所有绑这个键的下拉一起换候选
cfg.gain.dyn_meta.range.set([0, 200])         # 滑块重排、数字框改上下限
cfg.gain.dyn_meta.title.reset()               # 回到声明处那行文字
```

`cfg.<键>.dyn_meta.<槽位>` 只装**写成 Field 的那些槽位**，拿到的永远是配置项，
`get` / `set` / `reset` / `on` 四件套和任何配置项完全一样，不用先判断是静态还是
动态。静态槽位不在里面（访问会抛 `AttributeError`）。

**可以往下套**：槽位指向的 Field 自己也有动态槽位时（例如 `RangeField` 的
`title` / `low_bounds` / `high_bounds` / `step` / `unit` / `low_label` /
`high_label` / `follow`），
取法一模一样 —— `cfg.gain.dyn_meta.range.dyn_meta.title`。
生成键就是「元数据的元数据」，任意深度都成立，不需要学新写法。

**要写自己的 `ConfigField` 子类时**（例如某个键要一种新的值形状），记住三条：

1. 新增字段的注解必须是 `MetaSlot[T]`（能运行时改）或 `EncSlot[T]`（数据的存法）
   —— 漏标会在**定义类时**直接 `TypeError`，不报的话那个属性永远改不了；
2. 重写了 `__post_init__` **必须**调 `super().__post_init__()`（漏了同样在定义类时
   报错）。只有**交叉约束**（像「`default` 必须落在 `range` 里」这种几个槽放一起
   才成立的）才需要重写它，单个槽的类型 / 约束检查基类已经做了；
3. **要加一个自己的值约束**（例如「这个路径必须以 `.wav` 结尾，少写后缀自动补上」），
   写一个 `Check` 子类给它 `label` / `run` / `hint` / `fix` 四样东西 —— 别在
   `__post_init__` 里手写 `isinstance` + 拼文案。同一个 `Check` 实例，静态槽用
   `meta_slot(..., check=它)`，运行期的值用它 Field 的 `rules()` —— 两边本来
   就是同一个判据。

**不要**再去 `entry._options = ...` / 销毁重建一行 / 自己在外面维护一张同步表
（这三个是没有这个能力时的绕法，现在属于绕路）。

`store_index` / `rgba` / `mode` / `value_type` / `fmt` / `default` **不是**元数据槽，
写成 Field 会报错——它们是数据的编码方式，改了就等于换一种存法。

元数据一变，**manager 就已经把宿主键按新元数据重算并落盘了**（`set` / `reset` /
加载三条边界都跑 `coerce`）。所以控件的 `_sync_meta` 只负责重建界面，**别在里面
再 `set` 一次**——那是和 manager 抢同一件事。

代价是钳制即写盘：值从 100 收到 50 之后，量程放回 200 也不会弹回 150。

## ④ 内存版的真正用途：让状态脱离控件

"复杂功能"之所以被搭成一张引用网，往往不是功能复杂，而是每个组件各自攥着
自己的状态、再互相通知。把状态放进共享键空间后，任何组件只依赖**键名**，
不依赖对方对象：写的一方 `cfg.key.set(v)`，需要的一方 `cfg.key.on(self._refresh)`。
谁先建、有几个视图、以后加第三个视图 —— 全都不用管，**那些"线"根本不需要存在**。

```python
# ❌ 组件互相认识：要拿引用、要担心谁先建、要挡信号、要双向回传
panel_a.speed_changed = lambda v: panel_b.slider.setValue(v)

# ✅ 组件互不认识，只认键名
cfg.speed.set(v)                       # 写的一方
cfg.speed.on(self._refresh_speed)      # 需要的一方，各自注册
```

所以**新功能默认先想内存版**：当前活动页 / 会话态 / 表单回显 / 预览参数 /
运行期动态增删的键 / 高频变化不该写盘的值（播放进度、按钮文字）。
`L3List` 每行内部就是一个 memory config。
判据是 **"这条值丢了用户会不会心疼？"** —— 会 → 文件版，不会 → 内存版。

**谁写这个键，按性质分两类**（别把这两类混成一条）：

- **设置类键**（绑在 `config_item=` 上的那些）：**允许有多个写入者** —— 同键两个控件
  各绑一次 `config_item=`、用户拖哪个都写，这就是双绑本身（见 ⑥）。
- **运行时 / 派生键**（进度、状态文字、脏标记）：**只有一个程序化写入者**，其余
  只 `on()` 或绑定读。这类键没人从界面上直接编辑，多一个写入者就没人说得清
  最后是谁改的。

## ⑤ 什么数据**不该**进配置

配置桥管的是**用户设置**（丢了会心疼、要跨启动保留、要能 reset）。
这三类**自己写盘是对的，不是绕路**，但要落在 `config_file/` 之外的私有目录：

- 随数据走的文档 / 旁车；缓存、可重建的中间产物；回滚 manifest。
- 以业务对象为键、值需要整份序列化的东西（如音色记忆那种 JSON 字符串塞进配置，
  是正当用法，不必拆表）。

判据：**"这是用户设置，还是随数据/机器走的产物？"** 后者别塞进配置目录。

## ⑥ 控件：界面怎么写

三层各管什么（**别跨层干对方的活**，这是这套框架唯一的结构约定）：

| 层 | 是什么 | 管什么 | 例子 |
|---|---|---|---|
| **L1 底座** | 裸 Qt 控件 | 只管显示和交互，**不碰配置** | `QSpinBox`、`QLineEdit`、`QComboBox` |
| **L2 输入控件** | L1 + 配置双绑 | **一个值**怎么读写：`value()` / `setValue(v)`、双向同步、回调 | `SpinEntry`、`LineEntry`、`ComboEntry` |
| **L3 展示层** | L2 + 标题 + 布局 | **一组控件**怎么组织并落到页面上：标题栏、说明、重置、闪烁定位、加进页面 | `SliderItem`、`PathItem`、`ColorItem` |

L2 的粒度是**一个值**，L3 的粒度是**一块界面**。L3 落地时基本都是「一行」，
但一行里可以放好几个控件 —— `RangeItem` 就是「一个双柄滑块 + 两个数字框」。

搭界面的标准写法是 L3 套 L2、L2 继承 L1；三层都可以手搓（见下），但**配置永远
只在 L2 那层读写** —— L1 不知道配置存在，L3 不自己算值。

| 我要做             | 用 |
|-----------------|---|
| 常规设置项（标题 + 值 + 重置） | L3：`SliderItem / CheckItem / ComboItem / ColorItem / TextItem / ImageItem / MultiItem / DateItem / PathItem / GradientItem / KeyItem`，`config_item=cfg.xxx, parent_layout=page` |
| 一个区间（上下限）       | L3：`RangeItem(cfg.gain.dyn_meta.range, page)` —— 一个双柄滑块 + 两个数字框，`low_bounds` / `high_bounds` 写在 `RangeField` 里 |
| 自己排版、无标题        | L2 Entry + `make_form_row("年龄", SpinEntry(config_item=…))`，或者L2 Entry + 自建精美布局 |
| 长得像L3配置项的自定义行   | `make_l3_item_box_title()` |
| 两个控件显示同一个值      | 两个各传**同一个** `config_item=`，框架自动联动（回环由方向分离挡住）。现成例子见 demo `sync_demo.py` |
| 一排可增删排序的条目      | `L3List(config_item=…, row_factory=PathEntry, keys=[…])`，行内用 **L2** 不用 L3 |
| 可折叠分组           | `HideItem(show_func=…)` |
| 任意控件转圈          | 框架提供的加载遮罩 |
| 只改显示、不写配置       | `value()` / `setValue(v)`（`setValue` 不写 config、不发信号、不刷同键控件） |
| 跳到某页并高亮某项       | `win.left.switch_to("home")` + `flash_config_widget(tag)` |
| 即时 tooltip    | `InstantTooltipMixin` / `InstantTipFrame` / `InstantTipLabel` / `InstantTipButton`（mixin 必须放继承列表**最左**） |
项目的tooltip统一使用框架提供的`即时 tooltip`，框架没有预混的，自己拿`InstantTooltipMixin`仿造框架的做法在统一模块中定义并混入。

**同键绑定的硬约束**：绑同一个键的控件必须约定**同一个类型和值域**。
框架没有统一归一化层 —— 后写的那一方会把值改成自己的类型，对端可能直接忽略
（`SliderEntry` 读到非数值就界面不动，但配置已经被改掉了）。

**要滑块 / 数字框的键，声明处就得有 `range` 和 `step`**（`SliderItem`、`SpinEntry`
缺一个就当场 `ValueError`：没有量程算不出位置，没有步进定不了精度）。两个是各自
独立的槽：只给 `range` 就只夹紧，只给 `step` 就只对齐网格、域无限。声明时没想好
给哪个，就说明那个键还不该用滑块。

一般情况使用L3即可，紧凑需求、特殊排版需求尽量使用L2，他们都自带配置双绑功能。

### 满足不了的时候：可以手搓 L3 / L2

上面两张表覆盖的是常见形态。真遇到表里没有的（特殊排版、卡片 / 分栏这种
**非一行**的块、非常规的读写交互、要把一个原生 Qt 控件直接绑进配置），
**不用绕开框架另写一套** —— 框架把 L3 / L2 的骨架也公开了，手搓出来的块 /
控件照样能对接：

| 想要 | 继承 | 骨架已经给了什么 |
|---|---|---|
| 自定义一整块 L3（标题 + 一组控件） | `RowBase` | `self.layout` / `self.inner` / `self.name_label` / `self.outer`、tag 注册、自动加进父布局、标题与 `desc` 从配置项取、跟着动态元数据变。它继承自 `QWidget`，所以**横向分栏、多行网格、卡片**都放得下，不需要一定是一行 |
| 自定义 L2 输入控件 | `ConfigBoundMixin` + 你的 L1 控件 | 双向绑定（`_sync_widget` 一处实现）、值变更回调、物理参数从配置项取（`_take_physical`） |
| 只是想要和现有行一样的标题区 | `make_l3_item_box_title()` | 标题栏布局，返回 `(layout, frame, label)` |
| 只想要个「标题 + 控件」的一行 | `make_form_row()` | 省掉自己算 margins |

写 L3 子类的规矩只有一条：**往 `self.layout` 里放控件**（确实要另起一行时才用
`self.outer`，它是纵向容器），需要值就调它里面那些
L2 的 `value()` / `setValue()`（基座不猜你的界面长什么样）。这样手搓的块和框架
自带的行的行为是同一套：配置联动、动态元数据、闪烁定位，不降级。

现成的样板是 `RangeItem`（`rows/range.py`）：一个 `[最低, 最高]` 区间交给一个
`RangeEntry` + 两个 `SpinEntry`，标题 / 说明 / 行程 / 步进 / 单位 / 随动全从
声明处读，三个子控件都不绑 config —— 值在 L3 这一层合并。**一个 L3 对应一个
复合值时就照这个写**：子控件拿 `value()` / `setValue()`，L3 负责「读整份 →
改一位 → 写回」，使用处只传 `config_item` + 父布局。

一个块管**一组值**时，把它们各绑各的 `config_item=` 即可 —— 仍然是一个值一个
L2，L3 只是把它们组织起来。

代价是它照旧吃「同键绑定必须同类型同值域」那条硬约束 —— 换控件不等于换语义。

## ⑦ 窗口 / 弹窗 / 通知

| 我要做 | 用 |
|---|---|
| 主窗口 + 侧栏导航 | `MainWin` + `MainLayout` + `LeftList/LeftGroup`（`batch()` 批量建页） |
| 启动注入样式/背景/图标 | `WinManager`（`source` 是无参回调，天然支持换肤） |
| 对话框（阻塞/非阻塞） | `Dialog` |
| 某种窗口全局唯一 | `SingletonMixin` |
| 无边框窗口 | `FramelessWin` |
| 整窗穿透、指定控件可点 | `ClickThroughMixin` |
| 壁纸层 | `WallpaperWinMixin` |
| 记住窗口位置 | `GeometryPersistMixin`（opt-in，500ms 防抖） |
| 禁止多开 | `SingleInstanceGuard` |
| 询问 / 信息 / 警告 / 错误 / 输入 | `ask` / `info` / `warn` / `error` / `input_dialog`（`MsgBox`） |
| 非阻塞横幅通知 | `NotifyOverlay` |
| 线程安全日志 | `Msg`（任意线程可调，接到界面） |
| 未捕获异常留痕 | `error_report` / `ErrorLogWindow`（**配置导入期就要装好**） |

## ⑧ 主题 / 热键 / 鼠标 / 线程 / 其它

| 我要做 | 用 |
|---|---|
| 换肤、主题变量、QSS | `StyleEngine`（46 套主题 + 变量 + QSS 模板）。顺序铁律：**定制 → `get_defaults()` → 建 config → `WinManager` 接线** |
| 补框架没给的 QSS（如 `QMenuBar`） | `engine.add_qss(...)`，**只用已有变量**；别 `setStyleSheet` 写死颜色 |
| 自动生成主题设置页 | `ThemePage` |
| 全局热键 | `HotkeyRegistry` + `key()` 声明 + `KeyboardUI`（键名即配置键） |
| 全局鼠标 | `mouse_hook` / `win_mouse_listener` |
| 子线程回 UI | `run_in_main` / `run_in_main_block` |
| 强制刷样式 | `flash_style`；框架管不到的（托盘 `QMenu`）用 `on_style_applied` |
| 分辨率缩放 | `resize_elem` / `de_resize_elem` |
| 静态资源路径 | `resolve_static` |
| 网络请求（非阻塞） | `xiaoe_net.net_pool.HttpPool(..., dispatch=run_in_main)`，回调收 `Outcome` |
| 激活码登录 | `active_backend`（实现 `LoginProvider`，含心跳重连） |

**回调放哪（三条路径别混用）**：

**`on()` 和 `value_changed` 都回到桥所在线程**，都能安全碰 UI。差别只有三处：

| | `cfg.value_changed` | `cfg.on(key, cb)` |
|---|---|---|
| 粒度 | **所有键**，`slot(key, value)` | **单个键**，`cb(value)` |
| 注册 | `.connect(slot)` / `.disconnect(slot)` | `.on(cb)` / `.off(cb)`，必须是同一个函数引用 |
| 生命周期 | Qt 信号：接收者是 **QObject 的绑定方法**时，对象销毁自动断开 | 普通 Python 列表（**强引用**），**永远不自动断**，必须手动 `off()` |

所以选法是：

| 场景 | 用 |
|---|---|
| 关心"任何键变了"（主题、脏标记、统一刷新） | `cfg.value_changed.connect(...)` —— 全键、能自动断开 |
| 关心某一个键（`speed` 变了更新某个标签） | `cfg.on("speed", cb)` —— 单键，但要自己 `off()` |
| **短命对象**（对话框、临时窗口）订阅 | **一律 `value_changed.connect`** —— 否则销毁路径上漏了 `off()` 就是野指针 |
| 纯界面内联动（"我变了，去刷隔壁那个标签"） | L3 / L2 的 `callback=` |

`callback=` 和上面两条是**不同类型的东西**：它在 `_commit_value`（界面 →
config）里跑，**只看得到这个控件自己提交的那一次**。程序化 `set()`、`reset()`、
同键的**另一个**控件改的，它都看不到 —— 那些要走 `value_changed`。
反过来，`callback=` 跟控件同生共死，不需要 `off()`。

**线程**：两条通知路径都回到**桥所在线程**，子线程 `set` 不等于子线程碰 UI。
唯一约束是**别把 `ConfigBridge` 建在子线程**。另外**别在 `on()` 回调里再套
`run_in_main`** —— 那会把"本轮"推成"下一轮事件循环"，和 `value_changed` 时序对不齐。

## ⑨ 交付前

- 自查：上面每一行本该用、我有没有绕开；绕开的**是否已进 `FRAMEWORK_GAPS.md`**；
- 交付说明里写清**比对结论**（"读了 demo 的哪页 / 框架的哪个实现，选了它的；缺 Y，绕法在 Z"）；
  项目若有 `tools/checks`，跑一遍把结果贴进回答。

---

这份文件是脚手架铺过来的，**别在项目里改它** —— 改了下次覆盖就没了。
升级框架后想同步这份，跑 `xiaoe-new . --agents --force`（只动这一个文件）。