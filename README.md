# xiaoe-config-manager

多进程安全的 JSON 配置文件管理器，纯 Python 标准库实现，零依赖。配置值常驻进程内存，读写线程安全，落盘是原子替换，子进程通过队列自动同步。

## 一套接口，三个后端

这个包里有三个类，用法几乎一样：都是先写一个声明式的配置类，再把类接上，然后 `cfg.字段.get()` / `.set()` / `.reset()`。

| 类                          | 值存在哪               | 单键读的开销  |
|----------------------------|--------------------|---------|
| `Config`                   | 进程内存，写时落盘到 JSON 文件 | 读内存     |
| `ConfigMemory`             | 进程内存里的 dict        | 读内存     |
| `ConfigInChildProcessPipe` | 子进程内存缓存，由主进程广播刷新   | 本进程内读内存 |

```python
from xiaoe_config_manager import (
    Config, ConfigMemory, ConfigInChildProcessPipe, ConfigKeysBase,
    IntField, TextField, default,
)

class AppKeys(ConfigKeysBase):
    """共用的Key类"""
    app_name = TextField(default="myapp")
    timeout  = IntField(default=30, range=(0, 600), step=1)
    remark   = default("")          # 老写法：只记默认值和类型，一样能用

class AppConfig(Config, AppKeys): ... # 组合
class AppMemory(ConfigMemory, AppKeys): ...  # 组合

cfg = AppConfig("app")                      # 落盘到 app.json
cfg.timeout.get()       # 30

mem = AppMemory()        # 只在内存里
mem.timeout.set(60)      # 只改内存

# 子进程中，将主进程管道生成的(set_q, get_q)传入。
child = ConfigInChildProcessPipe(set_q, get_q)   # 子进程里，自动和主进程同步
child.app_name.get()    # 读本地缓存，不跨进程
child.app_name.set("app_1")  # 自动广播到全部进程，开销较大但是可以接受
```

## 读操作都在内存里

除 `get('all')` 外，所有读都直接取当前进程内存里的副本。界面刷新、事件回调这类每秒几百次的路径可以放心读。

程序跑起来之后，手动改 `<name>.json` 不会生效。文件版如果确实需要重读，调用 `cfg.get("all")` 即可从文件重读。

## 安装

```bash
pip install xiaoe-config-manager
```

要求 Python 3.10 以上。

## 快速开始

1. 声明Keys类，
2. 与Config类组合并实例化

```python
from xiaoe_config_manager import Config, BoolField, ConfigKeysBase, IntField, TextField

class AppKeys(ConfigKeysBase):
    app_name = TextField(default="myapp")
    timeout  = IntField(default=30, range=(0, 600), step=1, unit="秒")
    debug    = BoolField(default=False)

class AppConfig(Config, AppKeys):
    ...

cfg = AppConfig(file_name="app_config")

cfg.app_name.get()      # "myapp"
cfg.timeout.set(60)     # 改内存并安排落盘
cfg.timeout.get()       # 60
cfg.timeout.reset()     # 恢复默认
cfg.flush()             # 立刻落盘，不等定时器
```

字段类就是「这个配置项长什么样」的声明处：值的类型、范围、步进、单位、选项都写在
这里一次。界面层直接读这些声明，不必在每个调用点再抄一遍。

**声明处这份 Field 也是规整规则，不只是存储。** `set` / `reset` / 加载三条边界都会
拿它把值收敛成合法的那一份，所以存进内存、落进 JSON、广播给子进程、派发给订阅者
的，始终是同一个已经合法化的值 —— 界面拿到什么就显示什么，不必再夹一次。

| 情况 | 结果 |
|---|---|
| 类型 / 形状根本不对（`IntField` 收到 `"abc"`、`ColorField` 收到字符串） | **抛** `TypeError` / `ValueError`，不写，内存停在调用前的合法状态 |
| 数值超出 `range` | 夹进区间（`set(9999)` → `1080`） |
| 数值不在 `step` 网格上 | 对齐到最近的格点（`0.53` → `0.55`） |
| `ChoiceField` 收到不在 `options` 里的值 | 退回 `default`（`"nope"` → `"auto"`） |
| 颜色分量越界 | 每个分量夹到 0~255 |

**还没规整的**：`ListField` 的**每一项**（整个列表过形状，元素原样存）、`DateField`
的日期文本（`fmt` 只给控件读）、`PathField` 的路径（存在性 / 后缀由界面和业务自己判）。
这几处要的是业务级校验，属于调用方，不归这个包。

| 字段类 | 值类型 | 常用参数 |
|---|---|---|
| `BoolField` | `bool \| None` | `default` |
| `TextField` | `str \| None` | `default` |
| `IntField` | `int \| None` | 可选 `range` / `step` / `unit` |
| `FloatField` | `float \| None` | 可选 `range` / `step` / `unit` |
| `ChoiceField` | 由 `options` 决定 | `options`，可选 `store_index` |
| `ColorField` | `list[int] \| None` | `default`，可选 `rgba` |
| `PathField` | `str \| None` | `default`，可选 `mode` / `file_filter` / `start_dir` / `check_exists` |
| `ImageField` | `str \| None` | `default`，可选 `file_filter` / `start_dir` |
| `DateField` | `str \| None` | `default`，可选 `fmt` |
| `DictField` | `dict \| None` | `fields`（键固定，逐个声明类型） |
| `ListField` | `list[T] \| None` | `default`，可选 `item` |
| `GradientField` | `list[dict] \| None` | 色标列表，每项 `{"pos": float, "color": [r,g,b,a]}` |
| `RangeField` | `tuple \| list \| None` | 两个数的 `NumberField`：`default` / `low_bounds` / `high_bounds` / `step` / `unit` / `low_label` / `high_label` / `follow`（**都可省**）；也能当 `NumberField.range` 那个槽 |

所有字段都支持 `title` / `desc` 两个描述性 slot。

`ConfigField` 是它们的基类，**业务里不需要直接用它** —— 它的类型参数是从
`default` 推的，写出来是 `T`（没有约束），`cfg.键.get()` 会落成 `Any`。
只在你要派生自己的字段类时才继承它。

**想做「什么限制都没有的数值键」，用 `IntField` / `FloatField` 不写 `range`、
不写 `step` 就行** —— 那才是它们的形状，类型检查照样在。不要为了「没有约束」
退到 `ConfigField`：那个连类型检查都不做（运行时收到 `"abc"` 也会照存）。

数值字段的 `range` 和 `step` **是两个独立的东西，各自可选**：

* `range=(0, 100)`：只夹紧，不吸附网格；
* `step=2`：只吸附网格 —— 语义是「无限域上的离散值」，值只能落在
  `default + N*step` 上（`default=0, step=2` 就是全体偶数），不夹紧；
* 两个都给：限额 + 网格，`range` 的 `lo` 就是网格基点；
* 都不给：任意数，只查类型。

「滑块 / 数字框必须能算出位置」是**控件**的要求，不是数据形状的要求 ——
`SliderItem` / `SpinEntry` 拿到缺 `range` 或 `step` 的 Field 会当场
`ValueError`，不会替你猜一个默认值。

```python
class AppKeys(ConfigKeysBase):
    # 范围、步进、单位都写在声明处
    height = IntField(default=500, range=(0, 1080), step=1, unit="px")

    # 只要夹紧、不要网格：不写 step
    timeout = IntField(default=30, range=(0, 600), unit="秒")

    # 只要网格、不要边界：值只能落在 default + N*step（default=0 时就是偶数）
    frame = IntField(default=0, step=2)

    # 什么限制都不要：两个都不写，只留类型检查
    retries = IntField(default=3)

    # 小数：range 也要写成小数，否则滑块会停在整数之间（会当场抛 ValueError）
    opacity = FloatField(default=0.85, range=(0.0, 1.0), step=0.05)

    # 从固定选项里挑一个；store_index=True 时存索引而不是原始值
    theme = ChoiceField(default="暗", options=("亮", "暗"), store_index=True)

    # 固定几个键的字典
    window = DictField(fields={
        "x": IntField(default=0, range=(-5000, 5000), step=1),
        "y": IntField(default=0, range=(-5000, 5000), step=1),
    })

    # 列表：元素类型由 item 决定
    paths = ListField(
        default=[{"path": ""}],
        item=DictField(fields={"path": PathField(default="")}),
    )
```

> 老写法 `default(...)` 也还可以使用，见 [旧写法 `default()`](#旧写法-default)。更推荐使用字段类。

### 点键访问和直接调用

声明过的键可以直接 `cfg.字段`，也可以走 `cfg.get("字段")`。两种写法操作的是同一份数据，可以混用。

| 写法 | 读 | 写 | 重置 |
|---|---|---|---|
| 点键访问 | `cfg.timeout.get()` | `cfg.timeout.set(60)` | `cfg.timeout.reset()` |
| 传键名 | `cfg.get("timeout")` | `cfg.set("timeout", 60)` | `cfg.reset("timeout")` |
| 显式句柄 | `cfg.item("timeout").get()` | `cfg.item("timeout").set(60)` | `cfg.item("timeout").reset()` |

`get("all")` 从文件中重读整份配置，`reset("all")` 重置整份。

> 旧名字 `configget` / `configset` / `configreset` 也还能用，它们内部转给 `get` / `set` / `reset`，行为完全一样，但**不建议在新代码里使用**。实现新的后端时覆写 `get` / `set` / `reset` 即可，不要覆写旧名字。

### 命名与扫描规则

1. 只收集 `ConfigKeysBase` 的子类，以及实现类自己的类体。
2. 类体里的**字段对象**（`ConfigField` 及其子类）会被收进 `FIELDS`，它的 `default`
   进 `DEFAULTS`。除此之外的裸值也接受，但必须是 `str`、`int`、`float`、`bool`、
   `list`、`dict`、`None` 之一，其它一律在类创建时抛 `TypeError`。判据是「它能不能
   当一个配置值」，不是猜作者想干嘛。类体里的方法、嵌套类、模块，以及下划线开头的
   名字，属于本来就不是配置项的东西，直接跳过，不算违规。
3. 键名撞了保留字会抛 `TypeError`，撞保留字只会破坏包的运作方式。检查分两层：先看固定清单（`config`、`fname`、`queues`、`default_config`、`item`、`memory`、`DEFAULTS`、`FIELDS`、`all` 等），再动态查实现类 MRO 上已有的属性名，所以 `get`、`set`、`on` 这些方法名同样不能当键名。`all` 尤其特殊：它是 `get('all')` 和 `reset('all')` 专用的键名。
4. 一条继承链上重复声明同一个键会抛 `TypeError`。兄弟基类同名不拦，按 MRO 走，优先取左。

```python
class ParentKeys(ConfigKeysBase):
    app_name = TextField(default="p")

class ChildKeys(ParentKeys):
    app_name = TextField(default="c")   # TypeError：继承链上已经有这个键

class Broken(ConfigKeysBase):
    pair = (1, 2)                # TypeError：tuple 不是配置值
    _RETRY = (1, 2, 3)           # 下划线开头，跳过，不报错
    def helper(self): ...        # 方法，跳过，不报错
```

> `tuple` 不在允许清单里。它写进 JSON 会退化成 `list`，读回来类型就变了，不如在声明时就拦下。

## 旧写法 `default()`

`default()` 仍然可用，它只做两件事：记下默认值、给类型检查器一个提示。它不带任何
「这个配置项长什么样」的信息（范围、选项、单位都得在用到的地方另写）。

```python
from xiaoe_config_manager import default

class AppKeys(ConfigKeysBase):
    app_name = default("myapp")       # 只是个字符串，不是 TextField
    timeout  = default(30)            # 类型是 int，但没有范围
    id_list  = default(None, list)    # 可空，第二个参数给类型
```

它和字段类可以混用，扫描规则一致。**什么时候还值得用**：值就是一个裸的
`str` / `int` / `list` / `dict`，确实不需要范围、选项、单位这些额外属性 —— 这时
`default(30)` 比 `ConfigField(default=30)` 短一点。

**`default(x)` ≠ `TextField(default=x)`，差得比看上去多。** 它运行时直接返回那个裸值
（纯 dict 规则），所以**不进 `FIELDS`**：`.field` 是 `None`、`.dyn_meta` 抛
`AttributeError`、`set` 不做任何类型或范围检查（`set("app_name", 123)` 就存成 `123`）。
要这层能力就得换成对应的字段类 —— 能力边界见[上一节](#不写声明类什么时候够用)。

需要注意它的类型推断有限：`default(None, list)` 只知道「是个 list」，元素类型要在
用到的地方自己标；而 `ListField(item=DictField(...))` 连元素的形状都写清了。

需要注意它的类型推断有限：`default(None, list)` 只知道「是个 list」，元素类型要在
用到的地方自己标；而 `ListField(item=DictField(...))` 连元素的形状都写清了。

## 类型注解

字段类的值类型直接来自类的定义，IDE 和类型检查器不用推断：

```python
class AppKeys(ConfigKeysBase):
    timeout  = IntField(default=30, range=(0, 600), step=1)   # int | None
    app_name = TextField(default="myapp")                     # str | None
    ports    = ListField(default=[], item=IntField(default=80, range=(1, 65535), step=1))

n: int = cfg.timeout.get()          # 通过（可能需要先判空，见下）
cfg.timeout.set(60)                 # 通过
cfg.timeout.set("oops")             # 类型检查报错
```

**每个字段的值类型都带 `| None`。** 配置值是从 JSON 读出来的，下面三种情况都会是
`None`，而且都合法：`default=None`（没设）、用户手改 `app.json` 删了那个键、旧版本
配置里还没有这个键。所以 `cfg.path.get()` 的静态类型是 `str | None`，用之前要判空。

想让类型更紧，就用基类自己标（**这是 `ConfigField` 唯一的正经用法** ——
它没有专用子类时才拿它当「给定类型参数的通用字段」）：

```python
from xiaoe_config_manager import ConfigField

class AppKeys(ConfigKeysBase):
    name = ConfigField[str](default="")     # -> str（default 必须真的不是 None）
```

字段写法`DictField` / `ListField` 的**元素**类型由它们自己的声明描述（`fields` / `item`），
不需要额外注解。

> 只写裸值（`timeout = 30`）运行时行为完全一样，但点键访问就没有静态检查了。

## 运行时读字段声明

控件、CLI、导出工具常常需要「这个键长什么样」，而不是「值是多少」。声明不应该被
抄到第二个地方，所以字段对象本身可以从两个入口取到：

```python
class AppKeys(ConfigKeysBase):
    height = IntField(default=500, range=(0, 1080), step=1, unit="px", title="高度")

# ① 类上：整张表（不推荐）
AppKeys.FIELDS["height"].range      # (0, 1080)
AppKeys.FIELDS["height"].unit       # "px"
AppKeys.DEFAULTS["height"]          # 500

# ② 实例上：从键句柄拿
cfg.height.field.range              # (0, 1080)
cfg.height.field.title              # "高度"
cfg.height.key                      # "height"
```

`FIELDS` 存的是**字段对象本身**，`DEFAULTS` 存的是**解析出来的默认值**（纯 JSON
值）。两者都由扫描类体得到，不用手写第二份。

用 `default()` 老写法声明的键，`FIELDS` 里也会有一项（是一个只带 `default` 的
`ConfigField`），所以读字段声明的代码不必区分新旧写法：

```python
AppKeys.FIELDS["app_name"].title    # ""（default() 没给 title）
```

`collect_defaults(cls)` 是取 `DEFAULTS` 的函数形式，给「只要一份默认值字典」的
场景用：

```python
from xiaoe_config_manager import collect_defaults

defaults = collect_defaults(AppKeys)     # {"height": 500, ...}
```

### 元数据槽写成 Field：它就变成配置项

标了「元数据槽」的位置（`range` / `step` / `unit` / `options` / `title` / `desc` …）
写成 Field 之后，那个元数据本身就成了一条普通配置项 —— 能落盘、能广播、
能 `on()`、子进程也读得到：

```python
class AudioKeys(ConfigKeysBase):
    gain = IntField(
        default=50,
        range=RangeField(default=(0, 100)),        # ← 动态：量程是运行时给的
        step=1,
        unit=TextField(default="%"),               # ← 动态
        title=TextField(default="增益"),            # ← 动态
    )
```

**读写动态元数据槽的推荐写法**：`cfg.<键>.dyn_meta.<槽位>`。

```python
cfg.gain.dyn_meta.range.get()      # -> [0, 100]
cfg.gain.dyn_meta.range.set([0, 200])
cfg.gain.dyn_meta.unit.set("dB")
cfg.gain.dyn_meta.title.reset()
cfg.gain.dyn_meta.range.on(lambda v: ...)
```

`.dyn_meta` 只装**写成 Field 的那些槽位**，拿到的是 `ConfigItemProxy`
（`get` / `set` / `reset` / `on` / `off`），不需要先判断「这个槽是静态还是动态」。
静态槽位不在里面 —— 它们是固定参数，访问会抛 `AttributeError` 并说明怎么改。

| 入口 | 静态槽位 | 动态槽位 | 没有动态元数据时 |
|---|---|---|---|
| `cfg.<键>.field.<槽>` | 裸值 | 代理 | `.field` 返回 Field 本体 |
| `cfg.<键>.dyn_meta.<槽>` | **不给**（抛） | 代理 | 抛 `AttributeError` |

> **内部会生成一条扁平键。** 每个动态槽位在 `DEFAULTS` 和落盘 JSON 里都会多出一条
> 键，名字是 `<键名>_<槽名>_dynamic_meta`（`meta_key()` 是唯一实现）。它确实是一
> 条普通配置键 —— 你硬要 `cfg.gain_range_dynamic_meta.set(...)` 也能跑通，行为
> 完全一致。但那是**内部命名**：别依赖它、别手写进代码。理由有三条：
>
> * 它是实现细节，命名规则以后可能改，`.dyn_meta.range` 不会；
> * 手写容易和作者自己的键撞（撞上了当场 `TypeError`）；
> * 看不出「改它会让宿主键跟着重算」，而 `.dyn_meta.range` 一眼就知道是在动量程。
>
> 所以：**推荐一律 `cfg.<键>.dyn_meta.<槽位>`**，把 `_dynamic_meta` 当成"内部是
> 怎么存的"去看待就够了。

槽位给裸值（`range=(0, 100)`）时它就是个普通参数 —— 不多一条键，行为也不变。

**元数据的元数据**：一个槽位指向的 Field 自己也可以有动态槽位，生成键继续当
键名用，再套一层同样的规则。任意深度都成立，取法不变：

```python
class AudioKeys(ConfigKeysBase):
    gain = IntField(
        default=50,
        range=RangeField(
            default=(0, 100),
            low_bounds=RangeField(default=(0, 200)),   # ← 下限的可动范围，也是配置项
            high_bounds=RangeField(default=(100, 300)),   # ← 上限的可动范围
            title=TextField(default="增益量程"),    # ← 区间的标题，也是配置项
        ),
        step=1,
    )

cfg.gain.dyn_meta.range.get()                    # -> [0, 100]
cfg.gain.dyn_meta.range.dyn_meta.title.get()     # -> "增益量程"
cfg.gain.dyn_meta.range.dyn_meta.low_bounds.set([0, 400])
```

内部分级生成键（`gain_range_dynamic_meta_title_dynamic_meta`），但和顶层一样：
**别记名字，从 `.dyn_meta` 指过去**。改最内层只影响它自己，改 `range` 本体才
连带重算宿主键。

**`RangeField` 是两个数的 `NumberField`**：它是一个**普通的一等字段**，既能
直接当配置项的值类型（`demo_range = RangeField(default=(20, 80))`），也能当
`NumberField` 的 `range` 槽。槽位和 `NumberField` 一一对应：

| `NumberField` | `RangeField` | 管什么 |
|---|---|---|
| `default` | `default` | 一个数 ↔ 一对数 |
| `range` | `low_bounds` / `high_bounds` | 每一端各自允许落在哪 |
| `step` | `step` | 网格与小数位 |
| `unit` | `unit` | 单位文本（进提示，不进数字框） |

**只有 `range` 拆成了两个** —— 这是唯一「分开设置」的槽位：两个柄各有各的
定义域。比值多出来的只有「每端叫什么」和「谁让路」：

```python
range=RangeField(
    default=(20, 80),
    low_bounds=(0, 90),      # 下限能拖到哪
    high_bounds=(10, 100),   # 上限能拖到哪
    step=1,
    unit="%",
    low_label="下限",
    high_label="上限",
    follow=False,      # 拖过头时阻止；True = 推着另一端走
)
```

`default` / `low_bounds` / `high_bounds` / `step` / `unit` 都能省 —— 和
`NumberField` 的 `default` / `range` / `step` 同一个口径，`None` = 这一项没给
（`low_bounds` / `high_bounds` 的 `None` 还多一层意思：那一端不设限）。写成
`TextField(default=...)` / `FloatField(...)` / `RangeField(...)` 它们就是运行时
可改的。

「画双柄滑块要能算出位置」是**控件**的需求：`RangeItem` 拿不到行程会当场
`ValueError`，声明处不替它把关。

越界和不在网格上的值**会被规整**（每一端夹进自己的域、对齐格点），和
`NumberField` 一模一样；只有形状不对（不是两个数、`min > max`）才当场抛。

### 写自定义 Field：`MetaSlot` + `meta_slot`

自己的 `ConfigField` 子类想要「某个属性可运行时改」，就把它做成元数据槽：

```python
from dataclasses import dataclass

from xiaoe_config_manager import ConfigField, IsNonBlank, MetaSlot, meta_slot

@dataclass(frozen=True, kw_only=True)
class ToneField(ConfigField[str]):
    #: 音色；写成 TextField(default=...) 就变成运行时可改的配置项
    tone: MetaSlot[str] = "温暖"
    #: 带约束的槽才需要 meta_slot
    note: MetaSlot[str] = meta_slot("", check=IsNonBlank())
```

`MetaSlot[...]` 这个注解**本身就是表态** —— 只写类型时直接赋值，不用调工厂。

| 名字 | 用途 |
|---|---|
| `MetaSlot[T]` | 元数据槽：收裸值 `T`，或者一个 `ConfigField`（动态） |
| `EncSlot[T]` | 编码槽：只收裸值 `T`，永远不能写成 Field |
| `meta_slot(default, *, required=False, check=None)` | 必填 / 带校验器的元数据槽 |
| `enc_slot(default, *, required=False, check=None)` | 同上，给编码槽用 |
| `meta_slot_fields(field)` | 这个 Field 上哪些槽位写成了 Field（= 哪些是动态的） |
| `check_declared_slots(field)` | 声明期验每个槽位的静态值（`__post_init__` 已自动调） |
| `check_slot_declaration(cls)` | 声明期查漏标（`ConfigField` 子类创建时自动调） |

**每个新增字段都必须表态**是哪一类，否则**定义这个类时**直接 `TypeError`：

| 类别 | 怎么写 | 含义 |
|---|---|---|
| 元数据槽 | `MetaSlot[T]` | 环境给的约束，运行时可换 |
| 编码方式 | `EncSlot[T]` | 数据的存法，永远不能写成 Field |

漏标不会报运行错误，只会让那个属性**永远**改不了 —— 所以框架在声明期就拦下。
`default` 豁免：它是这个值本身，不是「这个值长什么样」。

### 校验器：声明期和运行期共用同一套判据

一个值合不合法（`Check`）算一遍，不合法怎么办（`Policy`）按位置分：

| 位置 | 策略 | 为什么 |
|---|---|---|
| 槽位 / `default`（写死在代码里） | `RAISE` | 写错了就是写错了，只能拒收 |
| 运行期的值（来自用户 / 文件 / 子进程） | `REPAIR` / `DEFAULT` | 不拒收，只夹紧 / 归默认 |

```python
from xiaoe_config_manager import Check, ConfigField, Policy

class WavPath(Check):
    """路径必须以 .wav 结尾；少写后缀就补上。"""

    def __init__(self):
        super().__init__(
            label="以 .wav 结尾的路径",
            run=lambda v: isinstance(v, str) and v.lower().endswith(".wav"),
            hint="只支持 wav 格式。",
            fix=lambda v: v if v.lower().endswith(".wav") else v + ".wav",
        )
```

同一个 `WavPath()` 实例两处都能用：

```python
# ① 静态槽：策略是 RAISE，不合法当场拒收
out_path: MetaSlot[str] = meta_slot("", check=WavPath())

# ② 运行期的值：策略是 REPAIR，少了后缀就补上
@dataclass(frozen=True, kw_only=True)
class SampleField(ConfigField[str]):
    policy = Policy.REPAIR
    def rules(self, meta=None):
        return (WavPath(),)
```

| 名字 | 用途 |
|---|---|
| `Check(label, run, hint="", fix=None)` | 一条判据。`run` 必须**全函数**（不抛），`fix` 为 `None` = 修不了 |
| `Policy` | `RAISE` / `REPAIR` / `DEFAULT`，每个 Field 一个 |
| `ConfigField.rules(meta)` | 运行期的判据表，**类型判据永远排第一** |
| 内置：`IsType` / `IsOneOf` / `IsNumber` / `IsPositive` / `InRange` / `IsNonEmptySeq` / `IsNonBlank` / `IsCallable` / `IsIntervalShape` / `IsStepShape` | 够用就不必自己写 |

`fix` 修出来的值必须自己过得了 `run`，否则 `repair()` 直接断言失败 ——
「内存里那份值永远合法」这条不能靠人肉 review 守。

## 值的类型：`ConfigValue` 与 `DATA_TYPES`

一个配置值能是什么，写死在 `ConfigValue` 里：

```python
ConfigValue = str | int | float | bool | None | list[ConfigValue] | dict[str, ConfigValue]
```

`DATA_TYPES` 是它的运行时版（给 `isinstance` 用），由 `ConfigValue` 推导，不是
另抄一份：

```python
from xiaoe_config_manager import DATA_TYPES

DATA_TYPES      # (str, int, float, bool, NoneType, list, dict)
isinstance(v, DATA_TYPES)
```

**没有 `tuple`。** 它写进 JSON 会退化成 `list`，读回来的类型就变了 —— 所以声明处
写 tuple 会在类创建时被拦下。要表达「一组值」用 `list`；要表达「固定几个分量」
（比如颜色）用 `ColorField`，它的值类型就是 `list[int]`。

## 订阅与通知

```python
cfg.on("timeout", lambda v: print("变了", v))       # 单键
cfg.value_changed(lambda k, v: print(k, v))         # 所有键
cfg.off("timeout", 回调)                            # 取消单键，要同一个函数引用
cfg.off_value_changed(回调)                         # 取消全键
```

`off` 和 `off_value_changed` 的取向一致：注销一个没注册过的回调抛 `ValueError`。例外是键本身从未出现过，`off` 对这种情况直接返回。

通知怎么来的，分几种情况：

| 场景                     | 派发方式                                          |
|------------------------|-----------------------------------------------|
| 本进程 `set`              | 当场派发，`set` 返回时值已生效                            |
| 本进程 `reset`（文件版 / 内存版） | 当场派发新值，`reset` 返回时监听器已经跑完                      |
| 本进程 `reset`（子进程管道）     | **不**当场派发；`RESET` 广播到达时才派发，派发的是正确的新值         |
| `reset("all")`         | 每个键各派发一条，再补一条 `("all", 整份 dict)`。三个后端一致        |
| 别的进程改了                 | 主进程只发变了的那个键，子进程更新本地缓存后派发它                     |
| 自己写出去又广播回来的回声          | `set` 的回声不派发（缓存早已乐观写过）；`reset` 的回声要派发（见下）    |

**通知的触发条件是"动过"，不是"值变了"。** `set` 一个和当前相同的值照样派发；
`reset("all")` 时值没变的键也照发。所以订阅者不要靠"收到通知"来推断"值确实
变了"，需要判断就自己比。

`reset("all")` 为什么要逐键发：订阅者通常只挂在自己那个键上
（`cfg.on(键, cb)`，或 `value_changed` 里判键），只发一条 `"all"` 的话它们
全都收不到。收尾那条 `("all", 整份 dict)` 负责表达**键集合动了** —— 某个键
重置后被删掉时不在新配置里，逐键发不出值。

同时订阅了某个键和 `"all"` 的，一次 `reset("all")` 会收到两条：一条针对该键，
一条 `"all"`。

三个后端的**派发次数和内容完全一致**：一次写就是一次通知，哪怕值没变，哪怕别人写了个和自己相同的值。子进程靠消息里的 `origin`（发起者 ID）忽略set自己的回声。

> **管道里的 `reset` 是异步的**：`cfg.reset("speed")` 返回时，监听器**还没被调用**，因为本地缓存要等主进程把新值广播回来才更新。文件版和内存版则是同步的，`reset` 返回时监听器已经跑完了。
>
> 不要写这种断言：
>
> ```python
> cfg.reset("speed") # ConfigInChildProcessPipe 实例
> assert hits == [50]        # ❌ 管道里此时 hits 还是空的，需等一小段时间。
> ```
>
> 要么等通知（在回调里继续），要么轮询到值变了为止。`set` 不受影响 —— 它是乐观写，返回时值已生效、通知也已派发。
>
> 为什么 `reset` 不干脆当场派发旧值：那会让监听器收到"旧值 → 新值"两次通知，和另两个后端的"一次重置一次通知"就对不上了。

派发点只有 `ConfigBase._dispatch` 一处。要接管通知（比如 Qt 把回调排队回自己的线程），重写这一个方法就够了，不要在别处另发通知。

单个回调抛异常不会影响别的回调，也不会冒给 `set` / `reset` 的调用方。异常会打一份堆栈后继续，走的是 `traceback.print_exc()`，所以 `sys.excepthook` 收不到这份。打包成 `console=False` 之后 stderr 是空的，想在发行版里看见，就重写 `_report_listener_error(key, callback)` 接到自己的错误上报里。

## 数据安全

**坏文件就报错，不覆盖。** `Config(...)` 只把 `FileNotFoundError` 当成"第一次运行、还没有文件"。文件损坏、编码不对、没有权限，一律原样抛出，此时文件一个字节都不会变，也不会留下临时文件：

```python
# app.json 里是 "{ 这不是 JSON "
Config("app", default_config={"a": 1})
# json.JSONDecodeError: Expecting property name enclosed in double quotes: ...
```

**落盘是延迟加原子写。** `set` 只改内存并重置一个 `save_delay` 秒（默认 0.5）的定时器，窗口内多次写只落盘一次。真正写文件时先写一个唯一命名的临时文件，再 `os.replace` 替换，替换遇到 Windows 上常见的瞬时 `PermissionError` 会退避重试。
如果直接以 `'w'` 打开原文件写，一旦序列化失败就会把文件截断成半截。

`reset`、`get('all')`、`flush()` 和进程正常退出（`atexit`）都会强制把待落盘的改动写出去。`flush()` 幂等，退出前、交给外部工具读之前、fork 之前都值得调一次。进程被强杀时 `atexit` 不跑，窗口内的改动会丢。

## 多进程

多进程场景下，主进程持有 `Config` 单例，每个子进程在主进程侧对应一个 `ConfigInMainProcessPipe`，子进程自己用 `ConfigInChildProcessPipe` 通信。

```python
import multiprocessing as mp
import threading

from xiaoe_config_manager import (
    Config, ConfigInMainProcessPipe, ConfigInChildProcessPipe,
    ConfigKeysBase, IntField, TextField,
)

class AppKeys(ConfigKeysBase):
    """主进程和子进程共用同一份声明。"""
    workers       = IntField(default=4, range=(1, 64), step=1)
    worker_status = TextField(default=None)
    master_status = TextField(default=None)


def worker(set_q, get_q):

    class AppConfigChild(ConfigInChildProcessPipe, AppKeys):  # 子进程中组合 Config、Keys
        ...

    # 子进程中使用传入的管道创建子进程配置实例，接口、对外行为、用法几乎与主进程的Config类一致
    cfg = AppConfigChild(set_q, get_q)
    print("子进程读到 workers =", cfg.workers.get())

    got_ok = threading.Event()

    def on_master(value):
        print("子进程收到 master_status =", value)
        got_ok.set()                      # 回调里放行主线程

    cfg.master_status.on(on_master)        # 主进程写 master_status 时回调这里

    cfg.worker_status.set("running")       # 乐观写：本地立即生效，再同步给主进程

    if not got_ok.wait(timeout=5):         # 等回调，不轮询
        print("子进程等 master_status 超时")

    cfg.close()

if __name__ == "__main__":

    class AppConfig(Config, AppKeys):... # 主进程中组合Config、Keys
    cfg = AppConfig(file_name="my_config") # 主进程中持Config单例，负责统一处理文件、广播

    got_running = threading.Event()

    def on_worker(value):
        print("主进程收到 worker_status =", value)
        got_running.set()                  # 回调里放行主线程

    cfg.worker_status.on(on_worker)        # 子进程写 worker_status 时回调这里

    main_pipe = ConfigInMainProcessPipe(cfg)    # 为每个子进程一个MainProcessPipe

    # 获取管道并传给子进程
    set_q, get_q = main_pipe.get_queues()

    p = mp.Process(target=worker, args=(set_q, get_q))
    p.start()

    if not got_running.wait(timeout=5):    # 等回调，不轮询
        print("主进程等 worker_status 超时")

    cfg.master_status.set("ok")             # 当场派发，并广播给所有子进程
    p.join()

    print("主进程最终配置 =", cfg.get("all"))
    main_pipe.close()
```

子进程中set一个配置时的数据流：

```text
子进程 set(v) ──→ 改自己的副本 ──→ set_queue ──→ 主进程 _loop() ──→ Config.set()
                                                                     │
                                                                     ▼
                                                    get_queue（只发这一个键）
                                                                     │
                                                                     ▼
                                                 子进程改本地缓存 → 派发这一个键
```

子进程的 `set` 不写文件，把请求交给主进程；`reset` 同样只发消息。主进程统一处理所有写和文件 IO，改完把**变了的那个键**发给所有子进程。子进程的 `get` 读本地缓存，没有跨进程开销。每个子进程需要独立的一对队列，也就是一个 `ConfigInMainProcessPipe` 配一个 `ConfigInChildProcessPipe`。

只有两种时候会传整份配置：子进程启动时向主进程要一份（拉取），以及 `reset("all")` 之后键集合整体变了、没法只发一个键（推送）。其余时候线上跑的都只有一个键。

子进程构造时会向主进程要一份完整配置并等它回来，等 30 秒还没到就抛 `RuntimeError`，通常意味着主进程的 `ConfigInMainProcessPipe` 还没起来，或者管道对象传错了。

用完记得调 `close()`：主进程和子进程两侧都要调，否则守护线程不会正常退出。

## 内存版

内存版（ConfigMemory）和文件版（Config类）的api、对外行为、用法几乎一致，区别就是没有文件读写。

当然，你也可以接入`ConfigInMainProcessPipe`+`ConfigInChildProcessPipe`实现内存配置的多进程同步。

```python
from xiaoe_config_manager import ConfigKeysBase, ConfigMemory, BoolField, IntField

class AppKeys(ConfigKeysBase):
    enable = BoolField(default=False)
    speed  = IntField(default=50, range=(0, 100), step=1)

class AppMemory(ConfigMemory, AppKeys):
    ...

mem = AppMemory()               # 用声明里的默认值
mem.speed.get()                 # 50
mem.speed.set(60)               # 只改内存
mem.speed.reset()               # 回到 50

mem2 = AppMemory({"speed": 99}) # 给了 dict 就是整份默认值，同时是 reset 目标
```

`mem2` 的键集合就是 `{"speed"}` —— `enable` 不存在，和文件版给 `default_config`
时的行为一样。要保留声明里的键就自己合 `{**AppKeys.DEFAULTS, "speed": 99}`。

## 动态默认值

`default_config_callback` 让你在初始化和重置时动态生成默认值：

```python
import socket
from xiaoe_config_manager import Config

def dynamic_defaults(current_config):
    return {
        "host":         "0.0.0.0",
        "port":         8080,
        "hostname":     socket.gethostname(),
        "worker_count": 4,
    }

cfg = Config(
    "dynamic_config",
    default_config={"host": "0.0.0.0", "port": 8080,
                    "hostname": "", "worker_count": 4},
    default_config_callback=dynamic_defaults,
    init_use_callback=True,
)

cfg.reset("all")    # 重置时会重新调用回调
```

## 默认值：三选一，选中的那一份独占

构造时**只挑一份**当默认值（`reset` 的目标），另外两份完全不参与。挑的顺序是：

| 顺序 | 什么时候用这一份 | 结果 |
|---|---|---|
| ① | 给了 `default_config_callback` 且 `init_use_callback=True` | 用回调的返回值 |
| ② | 否则给了 `default_config`（**空 dict `{}` 也算给了**） | 用传进来那一份 |
| ③ | 两者都没有 | 用类声明的 `DEFAULTS` |

**这是"独占"，不是"优先级高一点"。** 走到 ① 就不再并 `default_config`，走到 ② 就不再
并 `DEFAULTS`。想让三份叠加，代码里没有隐藏的层叠 —— 自己合：

```python
cfg = AppConfig("app", default_config={**AppKeys.DEFAULTS, "port": 9000})
```

`Config`（文件）、`ConfigMemory`（内存）、`ConfigInChildProcessPipe`（子进程）**用的是同一条
规则**：前两者各自挑，子进程那版不自己挑（它的默认值由主进程广播下来）。
所以换后端不会改变"配置里有哪些键"。

`init_use_callback=False` 只是跳过 ①，退到 ②/③ —— 它不影响 `reset` 时对回调的调用
（`reset` 总会重新调回调）。

## 不写声明类：什么时候够用

键名运行时才凑得出来（主题变量、热键表、`步骤|标签` 这类）、默认值也是一张算出来的表 ——
这时不必为了「当配置用」去造一个 `ConfigKeysBase` 子类，给一份 dict 就够：

```python
cfg = Config("perf", default_config=基线表())    # 要落盘
cfg = ConfigMemory({"x": 1})                    # 只在内存

cfg.get("步骤|标签")        # 读
cfg.set("步骤|标签", 5)     # 写：落盘 / 合并写盘 / 原子写 / 广播 / 派发，一样不少
cfg.reset("步骤|标签")      # 回到 dict 里那个值
cfg.on("步骤|标签", cb)     # 订阅，签名 (value)
cfg.get("all")              # 整份
```

照常可用的：原子写（`mkstemp` + `os.replace` + Windows `PermissionError` 重试）、
`save_delay` 合并写盘（默认 0.5s）、`config_lock`（可重入）、构造时读盘并用这份 dict
补齐缺键、`reset` / `on` / `value_changed`、三个后端语义一致、子进程广播。
**只有「声明」带出来的那几样会没有** —— 见下表。

### 能力边界

声明里给的是**裸值**还是 **Field**，决定规整；有没有**类属性声明**，决定点操作。两件事互不牵连：

| 定义方式 | `cfg.键` 点操作 | 缺键补默认 | 规整 | `item().field` | `item().dyn_meta` |
|---|---|---|---|---|---|
| 纯 dict（`default_config=` / `ConfigMemory({...})`） | ✗ | 只有 dict 里那些 | ✗ | `None` | `AttributeError` |
| 类里声明裸值 `speed = 50` | ✓ | ✓ | ✗ | `None` | `AttributeError` |
| 类里声明 `default(50)` | ✓ | ✓ | ✗ | `None` | `AttributeError` |
| 类里声明 Field | ✓ | ✓ | ✓ | Field | 有动态槽才有 |
| 声明 Field + `default_config=` | ✓ | 只有 dict 里的键 | ✓ | Field | 同上 |
| 声明 Field + `default_config_callback` | ✓ | 只有回调返回的键 | ✓ | Field | 同上 |

**规整**指：超 `range` 夹回端点、不在 `step` 网格上吸附、`ChoiceField` 选项不认退默认、
形状不对抛 `TypeError`。只有 Field 有这一层 —— 裸值、`default()`、纯 dict 的键都是原样存。
`range` / `step` 各自可选，**只规整声明了的那一项**：只给 `range` 就只夹紧，只给 `step`
就只吸附（`step` 同时代表浮点的精度），两个都不给就只剩类型检查。

**点操作**来自类上的 `DEFAULTS` 扫描。纯 dict 没有这一层，但 `cfg.get("speed")` 和
`cfg.item("speed").get()` 照常；`.field` 给 `None`、`.dyn_meta` 抛 `AttributeError`
（没有 Field 就没有动态元数据 —— 声明了 Field 但槽位全是裸值的，也同样没有）。

**两条会咬人的**：

1. 给了 `default_config`（或 `default_config_callback` 的返回值）就是**整份**默认值，
   `DEFAULTS` 整份不参与。只给一部分键时，声明里其它键**根本不存在**（`get` 抛
   `KeyError`，`reset("all")` 之后也还是没有）。要合并就自己写
   `{**AppKeys.DEFAULTS, **你的}`。
2. **空 dict 也算"给了"**：`Config(path, default_config={})` / `ConfigMemory({})` 是
   一份空配置，不是"退回声明默认值"。要后者就别传这个参数。

**这条规则三个后端一样**（`Config` / `ConfigMemory` / 子进程那版不自己挑默认值，
它由主进程广播下来）。想换后端不会改变键集合。

**未声明的键**：`set` 接受（临时状态方便），但 `reset("那个键")` 抛 `KeyError`，
`reset("all")` 会把它丢掉 —— 它在配置里，却不在任何一份默认值里。

**规整是按实例自己类上的 `FIELDS` 做的**，不是按主进程的。子进程那边没挂声明，
它 `set` 完之后本地那份就还是原样（乐观写），要等主进程规整完、把广播带回来才纠正；
挂上同一份声明就没有这一段 —— 两边同时收敛。所以子进程也要 `ConfigInChildProcessPipe,
AppKeys` 一起挂。

## API 参考

### ConfigApi

三个后端的统一接口（Config、ConfigInChildProcessPipe、ConfigMemory）。

| 成员 | 说明 |
|---|---|
| `get(key)` | 读一个键，`key="all"` 返回整份 dict，缺键抛 `KeyError`，返回值是深拷贝 |
| `set(key, value)` | 写一个键，存的是深拷贝。返回时值已生效。`key="all"` 抛 `TypeError` |
| `reset(key)` | 恢复默认值，`key="all"` 恢复全部 |
| `on(key, cb)` / `off(key, cb)` | 单键订阅，回调签名 `(value)` |
| `value_changed(cb)` / `off_value_changed(cb)` | 全键订阅，回调签名 `(key, value)` |

### ConfigBase

行为层，模板方法、订阅、锁、广播、唯一派发点都在这里。`Config` 和 `ConfigMemory` 是它的平级子类，子进程管道也继承它。

子类只需要实现五个方法：`_read`、`_read_all`、`_write`、`_apply_reset`、`_save`（内存版和管道的 `_save` 是空实现）。`set` 和 `reset` 负责加锁、调这些方法、落盘广播、解锁、派发，所以"写完必须派发一次"这条纪律只有一处实现。

| 方法 | 说明 |
|---|---|
| `_dispatch(key, value)` | 唯一派发点，要接管通知就重写它 |
| `memory(defaults=None)` | 类方法，造一个内存版的自己，见「内存版」 |
| `update_config()` | 把当前配置推给所有注册过的子进程队列 |
| `configupdate_config(key, last_value=None)` | 默认值热更新，用户没改过该键时同步成新默认值。需要预置 `"{key}_reseted": False` 标记，缺了抛 `KeyError` |
| `item(key)` | 取一个显式字段句柄 |

### Config

```python
Config(
    file_name="config",
    default_config=None,
    default_config_callback=None,
    init_use_callback=True,
    save_delay=0.5,
    save_on_exit=True,
)
```

| 参数 | 说明 |
|---|---|
| `file_name` | 配置文件名，不含 `.json` |
| `default_config` | 静态默认值。**给了就是整份**（不并 `DEFAULTS`），缺失的键自动补齐 |
| `default_config_callback` | 动态默认值回调，参数是当前配置，重置时再次调用。**给了就整份用它** |
| `init_use_callback` | 初始化时是否用回调拿默认值（`False` 只是跳过回调层，退到 `default_config` / `DEFAULTS`） |
| `save_delay` | `set` 后延迟多少秒落盘，窗口内多次写合并成一次。`<= 0` 表示每次立即写 |
| `save_on_exit` | 是否注册 `atexit`，进程正常退出时自动 flush |

行为要点：

- 构造时只捕 `FileNotFoundError`，其余异常上抛，坏文件不被覆盖
- 缺的键自动补进文件，只补缺的，不覆盖已有的
- `set` 延迟落盘，`reset` 立即落盘（写失败会打堆栈、保留待写标记，下次 flush 重试）
- `get('all')` 先 flush 再重读文件，等于强制同步一次
- `path` 是 `"<file_name>.json"`，父目录必须已存在，这个类不建目录

### ConfigMemory

| 项 | 说明                        |
|---|---------------------------|
| `ConfigMemory(default_config=None)` | 配置初始值。**给了就是整份**默认值，不与声明合并 |
| `get(缺键)` / `reset(缺键)` | 抛 `KeyError`，与文件版一致       |
| `get('all')` | 返回整份配置的深拷贝                |
| `set(key, value)` | `key="all"` 抛 `TypeError` |

### ConfigKeysBase / ConfigDeclareMixin / ConfigItemProxy

| 名字 | 说明 |
|---|---|
| `ConfigKeysBase` | 纯声明基类，`DEFAULTS` 是普通 dict，`FIELDS` 是字段对象表，任何后端都能消费 |
| `ConfigDeclareMixin` | 把声明键做成实例上的 property，`ConfigBase` 已继承 |
| `ConfigItemProxy[T]` | 字段句柄，有 `.get()` / `.set(v)` / `.reset()` / `.on(cb)` / `.off(cb)`，以及 `.key` / `.field` / `.dyn_meta`。`.field` 是「这份声明长什么样」，`.dyn_meta.<槽位>` 是「那个槽位的配置项」（见上） |
| `collect_defaults(cls)` | 扫出一个类认哪些键、默认值各是多少 |
| `default(value)` / `default(None, type_)` | 旧写法，只声明默认值和类型提示 |

`ConfigItemProxy` 由 `ConfigDeclareMixin` 自动生成，不要手动实例化。

### 字段类

`ConfigField` 是基类，下面这些都是它的子类。**它们既是声明，也是规整规则** ——
范围、选项、步进写在声明处一次，声明期验默认值、运行期验写入值（越界夹回、选项
不认识退默认、形状不对直接抛），界面因此不用再夹一遍。

| 类 | 值类型 | 独有参数 |
|---|---|---|
| `ConfigField` | 由 `default` 决定 | —（基类，别直接用） |
| `BoolField` | `bool \| None` | — |
| `NumberField` | `int \| float \| None` | `range`、`step`、`unit`（前两个各自可选） |
| `IntField` | `int \| None` | 同上，`step` 给了就必须是整数、`default` 必须是整数 |
| `FloatField` | `float \| None` | 同上，`default` 接受任何数 |
| `ChoiceField` | 由 `options` 决定 | `options`、`store_index` |
| `ColorField` | `list[int] \| None` | `rgba` |
| `TextField` | `str \| None`（`value_type` 可改成数字） | `value_type` |
| `DateField` | `str \| None` | `fmt` |
| `ImageField` | `str \| None` | `file_filter`、`start_dir` |
| `PathField` | `str \| None` | `mode`、`file_filter`、`start_dir`、`check_exists` |
| `DictField` | `dict \| None` | `fields`（键固定） |
| `ListField` | `list[T] \| None` | `item` |
| `GradientField` | `list[dict] \| None` | `item`（自动填成色标形状） |
| `RangeField` | `tuple \| list \| None` | 两个数的 `NumberField`：`low_bounds` / `high_bounds` / `step` / `unit` / `low_label` / `high_label` / `follow`（`default` 和这些都各自可选） |

公共参数：`default`、`title`、`desc`。

`NumberField` 是两个数值字段的共同基类，所以「按 `NumberField` 判断」的代码同时
覆盖 `IntField` / `FloatField`。

```python
from xiaoe_config_manager import NumberField

isinstance(AppKeys.FIELDS["height"], NumberField)    # IntField -> True
```

### ConfigInMainProcessPipe

主进程侧的管道口，每个子进程创建一个。

| 成员 | 说明 |
|---|---|
| `child_id` | 分配给这个子进程的 ID（`"child-1"`、`"child-2"`……） |
| `get_queues()` | 返回 `(set_queue, get_queue)`，传给子进程 |
| `close()` | 停止监听线程并注销队列 |

它把队列注册进 `config.queues`，于是主进程每次 `set` 都会自动广播。收到子进程消息后直接调 `config.set` / `config.reset`，通知由配置对象自己发，这里不再另发。

`child_id` 不用额外传参：子进程构造时会用 `GETALL` 向主进程要一份初始配置，主进程在同一条回复里把 ID 一起给它。所以 `get_queues()` 和构造签名都没变。

### ConfigInChildProcessPipe

```python
ConfigInChildProcessPipe(config_set_queue, config_get_queue)
```

| 方法 | 说明 |
|---|---|
| `child_id` | 主进程分配的 ID，构造时领到；发消息时带上，用于识别回声 |
| `get(key)` | 读本地缓存，缺键抛 `KeyError` |
| `get("all")` | 本地整份配置的副本，是最近一次广播的快照 |
| `set(key, value)` | 乐观写，先改本地缓存再发消息 |
| `reset(key)` | 悲观重置，只发消息，本地缓存等广播回来才变；通知也在那时才发（见「订阅与通知」） |
| `on` / `off` / `value_changed` / `off_value_changed` | 订阅，跨进程变更自动派发到这里 |
| `close()` | 停止同步线程 |

`get("all")` 是快照而不是实时值：自己刚 `set` 的一定在，别的进程刚写的可能还没到。

## 注意事项

**进程模型**

- 同一个配置文件必须对应一个 `Config` 单例，多个实例同时写同一个文件会互相覆盖
- 每个子进程要独立的一对队列
- 主进程和子进程两侧的管道对象用完都要 `close()`
- 文件名不带 `.json`，父目录要先自己建

**落盘与读取**

- `set` 返回时值只在内存里，要保证已经进文件就调 `flush()`，但是通常没必要刻意调用
- 强杀进程时 `atexit` 不跑，窗口内的改动会丢
- 程序运行期间手改配置文件不生效
- 子进程的 `get('all')` 是最近一次广播的快照，要实时值就回主进程读
- 子进程 `reset()` 返回时通知还没发，别在它后面立刻断言回调已经跑过

**键名**

- 声明键名别用方法名和框架内部属性名，撞了会在类创建时抛 `TypeError`
- 没声明的键走 `cfg.item("键名")`，`all` 除外

## 许可证

MIT

