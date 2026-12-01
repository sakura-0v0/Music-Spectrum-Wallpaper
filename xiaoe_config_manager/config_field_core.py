"""配置项机制层：类型别名、槽位工厂、注解解析、声明期检查、Field 基类。

这里只有「机制」，没有任何具体的 Field 类 —— 具体那些（``IntField`` /
``PathField`` / ``ListField`` …）在 :mod:`xiaoe_config_manager.config_field_classes`。
分开的理由：机制很少动，Field 类会随需求持续增加；混在一个 1700 行的文件里，
每次加一个 Field 都要在一堆机制代码中间找位置。

两个模块的关系
--------------
``core → classes``，单向。core 不认识任何一个具体 Field 类，它对「动态槽位」的
全部认知就是 ``isinstance(value, ConfigField)`` 这一句，所以不存在循环依赖。

公开名字
--------
``MetaSlot`` / ``EncSlot`` / ``meta_slot`` / ``enc_slot`` / ``meta_key`` /
``meta_slot_fields`` / ``check_declared_slots`` / ``check_slot_declaration`` /
``META_KEY_SEP`` / ``META_KEY_SUFFIX`` / ``PathMode`` / ``PATH_MODES`` /
``ConfigField``。

使用侧**不需要**从这里 import —— 一律走 :mod:`xiaoe_config_manager.config_field`，
那个文件把两者聚在一起。
"""

from __future__ import annotations

import types
from dataclasses import dataclass, field as _dc_field
from functools import lru_cache
from typing import (
    TYPE_CHECKING, Annotated, Any, Callable, ClassVar, Generic, Literal,
    TypeVar, Union, get_args, get_origin, get_type_hints, overload,
)

from xiaoe_config_manager.config_check import (
    Check,
    Policy,
)

if TYPE_CHECKING:
    from xiaoe_config_manager.config_dot import ConfigItemProxy

T = TypeVar("T")


#: 一个元数据槽在**声明处**允许的类型：裸值 ``T``，或者一个 :class:`ConfigField`。
#:
#: 两者二选一，决定了这个槽是静态还是动态::
#:
#:     range: MetaSlot[tuple] = meta_slot(required=True)
#:     NumberField(range=(0, 100), step=1)              # 静态：槽里就是 (0, 100)
#:     NumberField(range=RangeField(default=(0, 100)),  # 动态：槽里是个 Field
#:                 step=1)
#:
#: 用别名而不是把 ``T | ConfigField`` 抄在每个槽位上：六处一样，抄多了必然有一处
#: 漏掉 ``ConfigField``，那一处就成了假报警（也正是 ``desc=TextField(...)``
#: 之前被 IDE 标黄的原因）。
#:
#: 注意它描述的是**声明处**。读到 ``cfg.<键>.field.<槽>`` 时手上是
#: :class:`~xiaoe_config_manager.config_dot.ConfigFieldView`，动态槽位会换成
#: :class:`~xiaoe_config_manager.config_dot.ConfigItemProxy` —— 那是读侧的事，
#: 和这个别名无关。
MetaSlot = Union[T, "ConfigField"]

#: 编码槽：声明处只收裸值 ``T``，**永远不能**写成 :class:`ConfigField`。
#:
#: 它和 :data:`MetaSlot` 是一对，回答同一个问题：这个槽会不会在运行时被改。
#:
#: * ``MetaSlot[T]`` —— **会**。写成 Field 时它变成一个普通配置项；
#: * ``EncSlot[T]`` —— **不会**。它描述的是「这个值怎么存」，改了等于换一种存法，
#:   那是数据迁移问题。
#:
#: 为什么要两种别名而不是一张名字白名单：白名单是**事后**查的（加了新字段要记得
#: 去改那张表，忘一次就静默漏掉整个功能），而注解是**写下那一刻**就表态 ——
#: 和 ``MetaSlot`` 并排放着，一眼看得出这个槽属于哪一类，类型检查器也看得见。
#:
#:     @dataclass(frozen=True, kw_only=True)
#:     class ToneField(ConfigField[str]):
#:         tone: MetaSlot[str] = meta_slot("温暖")      # 能改 → 变成配置项
#:         voiced: EncSlot[bool] = enc_slot(False)      # 不能改 → 只是参数
#:
#: 标记本身（``_ENC``）是本模块的私有约定，作者永远只写 ``EncSlot[T]``。
EncSlot = Annotated[T, "encoding"]


#: dataclass 字段 metadata 上的标记键：这个槽位**可以**写一个 :class:`ConfigField`。
#:
#: 标了的槽位叫「元数据槽」。声明处写成裸值时它就是一个普通参数（老写法，
#: 一个字节都不变）；写成 Field 时本类会在扫描阶段自动生成一个**扁平配置键**
#: （``<键名>_<槽名>_<统一后缀>``），于是这个参数从「类级常量」变成「可运行时改的配置项」::
#:
#:     class AppKeys(ConfigKeysBase):
#:         volume = IntField(
#:             default=50,
#:             range=RangeField(default=(0, 100)),     # ← 动态槽
#:             step=1,
#:             unit=TextField(default="%"),            # ← 动态槽
#:         )
#:
#:     AppKeys.DEFAULTS        # {'volume': 50,
#:                             #  'volume_range_dynamic_meta': (0, 100),
#:                             #  'volume_unit_dynamic_meta': '%'}
#:     cfg.volume.field.range  # → ConfigItemProxy(owner, 'volume_range_dynamic_meta')
#:
#: 「一条校验器」挂在 dataclass 字段 metadata 上的键。
_CHECK_META = "config_checks"


def _as_checks(check: "Check | tuple | list | None") -> tuple:
    """把 ``check=`` 收到的东西收敛成元组。"""
    if check is None:
        return ()
    if isinstance(check, Check):
        return (check,)
    return tuple(check)


def meta_slot(
    default: Any = None, *,
    required: bool = False,
    check: "Check | tuple | None" = None,
    **kwargs,
) -> Any:
    """造一个「元数据槽」dataclass 字段 —— 需要**必填**或**带校验器**时才用。

    注解写 ``MetaSlot[T]`` 是表态（这个槽能运行时改）；本函数只额外做两件事：
    必填，或者挂一条值约束。

    **只写类型的话根本不用调它，直接赋值就行**::

        @dataclass(frozen=True, kw_only=True)
        class ToneField(ConfigField[str]):
            tone: MetaSlot[str] = "温暖"                 # 类型对了就够了
            mood: MetaSlot[str] = meta_slot(             # 有额外约束
                "平静", check=IsNonBlank(),
            )
            pitch: MetaSlot[float] = meta_slot(required=True)

    Args:
        default: 槽位的默认值（裸值用）。
        required: ``True`` = 这个槽必填（等价于 ``dataclasses.field()`` 无默认值）。
        check: 一条 :class:`~xiaoe_config_manager.Check`，或它们的元组。
        **kwargs: 原样传给 ``dataclasses.field``。

    Returns:
        ``dataclasses.field(...)`` 对象。
    """
    metadata = dict(kwargs.pop("metadata", None) or {})
    checks = _as_checks(check)
    if checks:
        metadata[_CHECK_META] = checks
    if required:
        return _dc_field(metadata=metadata, **kwargs)
    return _dc_field(default=default, metadata=metadata, **kwargs)


def enc_slot(
    default: Any = None, *,
    required: bool = False,
    check: "Check | tuple | None" = None,
    **kwargs,
) -> Any:
    """造一个「编码槽」dataclass 字段 —— 注解写 ``EncSlot[T]``。

    和 :func:`meta_slot` 同形，唯一区别是它表达的是「这个槽**不能**运行时改」。
    同样只在必填 / 带校验器时才需要用。

    Args:
        default: 槽位的默认值。
        required: ``True`` = 必填。
        check: 一条 :class:`~xiaoe_config_manager.Check`，或它们的元组。
        **kwargs: 原样传给 ``dataclasses.field``。

    Returns:
        ``dataclasses.field(...)`` 对象。
    """
    return meta_slot(default, required=required, check=check, **kwargs)



# ── 注解 → 槽位类型 ────────────────────────────────────────
#
# 一次解析、按类缓存。``get_type_hints`` 要把 ``from __future__ import
# annotations`` 那些字符串求值，所以不能每个实例算一遍。

@lru_cache(maxsize=None)
def _hints_of(cls: type) -> dict:
    """``cls`` 全部字段的类型注解（含 ``Annotated`` 里的元数据）。"""
    return get_type_hints(cls, include_extras=True)


def _is_enc(hint: Any) -> bool:
    """这个注解是不是 ``EncSlot[...]``（``Annotated`` 且带编码标记）。"""
    return get_origin(hint) is Annotated and "encoding" in get_args(hint)[1:]


def _unpack(hint: Any) -> tuple[tuple, bool]:
    """把注解拆成 ``(允许的静态类型, 是否允许 None)``。

    ``MetaSlot[str | None]`` → ``((str,), True)``；``ConfigField`` 这一支被剥掉
    （它是"动态"的那一种，由 :func:`meta_slot_fields` 负责）。剥不干净的类型
    （``Any`` / 未解析的前向引用 / 参数化的泛型）一律**不参与类型检查** ——
    宁可漏验，也不能对 ``Any`` 做 ``isinstance``（那是 ``TypeError``）。
    """
    origin = get_origin(hint)
    if origin is Annotated:
        hint = get_args(hint)[0]
        origin = get_origin(hint)
    if origin is Union or origin is types.UnionType:
        args = get_args(hint)
    elif origin is not None:
        # 参数化的泛型（``dict[str, int]`` 那种）：按它的裸类型验
        args = (origin,) if isinstance(origin, type) else ()
    else:
        args = (hint,)
    allowed: list = []
    allow_none = False
    for item in args:
        if item is type(None):
            allow_none = True
        elif item is ConfigField or getattr(item, "__forward_arg__", "") == "ConfigField":
            continue                    # 动态的那一支，不参与类型检查
        elif isinstance(item, type) and item is not Any:
            allowed.append(item)
    return (tuple(allowed), allow_none)


@lru_cache(maxsize=None)
def _slot_spec_of(cls: type) -> dict:
    """``{字段名: (允许的静态类型, 是否允许 None, 是否可动态, 校验器元组)}``。

    全从注解 + ``dataclasses.field`` 的 metadata 推出来，**不另存一份** ——
    注解说类型，``check=`` 说额外约束，两者都跟着声明走，不可能漂。
    """
    hints = _hints_of(cls)
    fields = cls.__dataclass_fields__
    out = {}
    for name, hint in hints.items():
        if name == "default" and not _is_enc(hint):
            continue                    # 值本身：豁免（见 _check_slots）
        allowed, allow_none = _unpack(hint)
        dynamic = not _is_enc(hint) and "ConfigField" in str(hint)
        out[name] = (
            allowed, allow_none, dynamic,
            fields[name].metadata.get(_CHECK_META, ()),
        )
    return out


def _slot_names_of(cls: type) -> frozenset:
    """``cls``（含继承来的）里哪些槽位是**元数据槽**（能写成 Field）。

    判据是注解：``MetaSlot[...]`` 里有 ``ConfigField`` 那一支。不再看 metadata
    标记 —— 标记和注解会漂，留一个真相就够了。
    """
    return frozenset(
        name for name, (_, _, dynamic, _) in _slot_spec_of(cls).items() if dynamic
    )


def meta_slot_fields(field: "ConfigField") -> dict[str, "ConfigField"]:
    """``field`` 里哪些槽位写成了 Field —— 也就是哪些元数据是**动态的**。

    老写法的 Field 一律返回空 dict（所有槽位是裸值），所以「有没有动态元数据」
    就是「这张表空不空」。扫描器拿它生成扁平键，控件拿它决定要不要订阅。

    Args:
        field: 声明处的 Field 实例。

    Returns:
        ``{槽位名: 该槽位的 Field}``，按声明顺序。
    """
    return {
        name: getattr(field, name)
        for name in _slot_names_of(type(field))
        if isinstance(getattr(field, name), ConfigField)
    }



def check_declared_slots(field: "ConfigField") -> None:
    """声明期统一检查：按注解与 ``check=`` 验每个槽位的**静态值**。

    这一条替掉了原先散在十几个 ``__post_init__`` 里的 ``isinstance`` + 拼文案。
    规则只有三条：

    1. 槽位的值是 :class:`ConfigField`（写成 Field = 动态）→ **跳过**；
       此刻还没有当前值，只有「将来会有一个」，那个 Field 自己已经验过。
    2. 值不对 → :meth:`Check.violation` 给出的文案，当场 ``ValueError``。
    3. 值对 → 再跑这个槽位挂的每条 ``Check``。

    声明期一律**拒收**（:class:`Policy` 为 ``RAISE``）：这里的值写死在代码里，
    错了就是写错了，没有「修一下继续」的余地。

    Args:
        field: 要检查的 Field 实例。

    Raises:
        ValueError: 某个槽位的值不合法。
    """
    for name, (allowed, allow_none, dynamic, checks) in _slot_spec_of(
            type(field)).items():
        value = getattr(field, name)
        if dynamic and isinstance(value, ConfigField):
            continue
        if value is None and allow_none:
            # ``None`` 是「这一项没给」，不是「给了一个坏值」—— 它连 ``check``
            # 都该跳过。注解写了 ``| None`` 的槽位（``range`` / ``step`` 这类
            # 可选元数据）靠的就是这一支。
            continue
        if allowed and not isinstance(value, allowed):
            names = " / ".join(t.__name__ for t in allowed)
            raise ValueError(
                f"{name} 的类型是 {names}"
                f"{' 或 None' if allow_none else ''}，"
                f"实际是 {type(value).__name__}：{value!r}。"
            )
        for chk in checks:
            if not chk.passes(value):
                raise ValueError(chk.violation(name, value))


def check_slot_declaration(cls: type) -> None:
    """声明期检查：``cls`` 上每个字段都得表态是元数据槽还是编码槽。

    dataclass 字段一共三类，作者新增一个时必须显式表态是哪种：

    1. 元数据槽 —— 注解 ``MetaSlot[T]``：能运行时改，写成 Field 就成了配置项；
    2. 编码槽 —— 注解 ``EncSlot[T]``：数据的存法，永远不能写成 Field；
    3. 漏标 —— **本检查拦的就是这种**。

    为什么必须拦：漏标的属性**永远不会**变成配置项，代码看起来却完全正常。
    ``dialog_width: int = 460`` 少写一次 ``MetaSlot``，这个旋钮就永久失去可配置性，
    而且没有任何报错 —— 只有等到有人问「为什么外部改不了」才发现。

    ``default`` 豁免：它是这个值本身，不是「这个值长什么样」。

    Args:
        cls: Field 类。

    Raises:
        TypeError: 有字段的注解既不是 ``MetaSlot`` 也不是 ``EncSlot``。
    """
    hints = _hints_of(cls)
    stray = []
    for name, hint in hints.items():
        if name == "default":
            continue
        if get_origin(hint) is ClassVar:
            continue                    # 类级常量（``policy`` 那种），不是槽位
        if _is_enc(hint) or "ConfigField" in str(hint):
            continue
        stray.append(name)
    if not stray:
        return
    raise TypeError(
        f"{cls.__name__} 上的 {sorted(stray)} 既不是 MetaSlot[...] 也不是 "
        f"EncSlot[...]。\n"
        f"每个字段都得表态：\n"
        f"  · 想让它能运行时改 → tone: MetaSlot[str] = \"温暖\"\n"
        f"  · 它是「值怎么存」的一部分 → voiced: EncSlot[bool] = False\n"
        f"漏标不会报运行错误，只会让这个属性永远改不了 —— 所以这里直接拦下。"
    )


#: 自动生成的扁平键内部的连接符。
META_KEY_SEP = "_"

#: 自动生成的扁平键**统一后缀**。
#:
#: 为什么要有它：生成键和作者手写的键住在同一张 ``DEFAULTS`` / 同一个 JSON 里，
#: 名字只差一个槽位名（``volume`` / ``volume_range``）时，撞键几乎是迟早的事 ——
#: 作者写一个 ``xxx_range``、别的库也写一个，谁也说不清哪个是生成的。
#: 挂一个「一眼看得出是生成的」后缀，撞键概率降到近乎为零，而且看键名就知道
#: 它不该被手写、改了它会连带重算宿主。
META_KEY_SUFFIX = "dynamic_meta"


def meta_key(key: str, slot: str) -> str:
    """动态元数据对应的扁平配置键名。

    命名规则只在这里说一次：扫描器用它注册键，控件用它取代理，**两边必须
    调用同一个函数** —— 各写一遍的话，改命名规则时必然漏一处。

    命名形状是 ``<键名>_<槽名>_<统一后缀>`` —— 后缀恒定在最后，所以「是不是
    生成键」看结尾就知道，不需要回头去查 ``FIELDS``。

    Args:
        key: 声明键名（``"volume"``）。
        slot: 槽位名（``"range"``）。

    Returns:
        ``"volume_range_dynamic_meta"``。
    """
    return f"{key}{META_KEY_SEP}{slot}{META_KEY_SEP}{META_KEY_SUFFIX}"


#: 「一个数」的运行时判据。``bool`` 是 ``int`` 的子类，但把 ``True`` 当范围
#: 端点显然是写错了，所以单独排除。
_NUMBERS = (int, float)


def _is_number(value: Any) -> bool:
    """``True`` 表示这是个当数值用的数（排除 ``bool``）。"""
    return isinstance(value, _NUMBERS) and not isinstance(value, bool)


def _as_range(value: Any) -> tuple:
    """把 ``range`` 收敛成 ``(min, max)``，形状不对当场抛。

    这是**类型**层面的检查（这个字段必须是一个区间），不是"值合不合适"——
    ``(0, 1080)`` 里放什么都行，但必须是两个数、且 ``min <= max``。

    Args:
        value: 声明里传的 ``range``。

    Returns:
        规范化的 ``(lo, hi)`` 二元组（``list`` 会被转成 ``tuple``）。

    Raises:
        ValueError: 不是二元组/二元素列表、元素不是数、或 ``min > max``。
    """
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ValueError(
            f"range 的类型是 (min, max) 二元组，实际是 {type(value).__name__}。"
            f"写 range=({value!r}, 100) 这种带括号的写法；只有一个数不是区间。"
        )
    if len(value) != 2:
        raise ValueError(
            f"range 必须正好两个数 (min, max)，实际给了 {len(value)} 个：{value!r}。"
        )
    lo, hi = value
    for name, item in (("min", lo), ("max", hi)):
        if not _is_number(item):
            raise ValueError(
                f"range 的 {name} 必须是数字（int / float），"
                f"实际是 {type(item).__name__}：{item!r}。"
            )
    if lo > hi:
        raise ValueError(
            f"range 的 min 不能大于 max：{value!r}。"
            f"（写反了的话滑块范围是空的，位置算出来是负数。）"
        )
    return (lo, hi)


def _check_step(value: Any) -> None:
    """``step`` 必须是正数，否则当场抛。

    ``position = (value - min) / step``：``step <= 0`` 直接除零或倒着走。

    Args:
        value: 声明里传的 ``step``。

    Raises:
        ValueError: 不是数、或是非正数。
    """
    if not _is_number(value):
        raise ValueError(
            f"step 必须是数字（int / float），实际是 {type(value).__name__}：{value!r}。"
        )
    if value <= 0:
        raise ValueError(
            f"step 必须是正数，实际是 {value!r}。"
            f"（位置 = (值 - min) / step，非正数算不出位置。）"
        )

#: 路径的三种取值模式：``file`` 选已存在的文件 / ``dir`` 选目录 /
#: ``save`` 选要写入的位置。
PathMode = Literal["file", "dir", "save"]

#: :data:`PathMode` 的全部取值（``mode`` 这个类型的定义域）
PATH_MODES: tuple[str, ...] = get_args(PathMode)


@dataclass(frozen=True, kw_only=True)
class ConfigField(Generic[T]):
    """所有额外属性的基类：只管「值 + 语义」。

    它同时是个描述符 —— 访问类属性拿到的是**默认值**，不是 Field 对象::

        class AppKeys(ConfigKeysBase):
            height = NumberField(default=500, range=(0, 1080), step=1)

        AppKeys.height                  # 500
        vars(AppKeys)["height"]         # NumberField(...)，扫描器从这里读

    没有这一步，把声明类当默认值字典用的代码会静默改行为。

    Args:
        default: 默认值。必须是可落盘的配置值（``str`` / ``int`` / ``float``
            / ``bool`` / ``list`` / ``dict`` / ``None``）；Field 本身不进
            ``DEFAULTS``。
        title: 行标题。L3 消费。
        desc: 补充说明。L3 消费，渲染成说明行还是悬停提示由控件决定。
    """

    #: 默认值。会进 ``DEFAULTS``、落盘、参与 ``reset``。
    #:
    #: 它**不是**元数据槽：本字段所有其它槽描述的是「这个值长什么样」，
    #: 而 ``default`` 是这个值本身，写成 Field 就等于「值的值是配置项」，没有意义。
    default: T | None = None

    #: 配置项的名字，L3 拿来当行标题。
    #:
    #: 元数据槽：写成 ``TextField(default="速度")`` 时自动多出一个扁平键
    #: ``<键名>_title``，改它等于把所有绑同一个键的行的标题一起改掉。
    title: MetaSlot[str] = meta_slot("")

    #: 这个配置项是干什么的。L3 自己决定渲染成说明行还是 tooltip。
    #:
    #: 元数据槽，同 :attr:`title`。
    desc: MetaSlot[str] = meta_slot("")

    #: 不合法怎么办 —— 每个 Field 一个，子类按需要覆写。
    #:
    #: 声明期一律 :attr:`Policy.RAISE`（值写死在代码里，错了只能拒收）；
    #: 运行期的值由 :meth:`coerce` 按这里写的策略收拾：夹紧 / 归默认。
    policy: ClassVar["Policy"] = Policy.RAISE

    def __post_init__(self) -> None:
        """按注解 + ``check=`` 验每个槽位的静态值。

        子类**可以**重写（交叉约束就必须重写），但**必须**调 ``super().__post_init__()``
        —— 否则这个类的所有槽位都不再验类型。漏调会在类创建时被
        :meth:`__init_subclass__` 拦下，不会等到跑起来才发现。
        """
        check_declared_slots(self)

    def __init_subclass__(cls, **kwargs) -> None:
        """类创建时把两件事一次说清：注解表态了吗、``super()`` 传下去了吗。"""
        super().__init_subclass__(**kwargs)
        check_slot_declaration(cls)
        fn = cls.__dict__.get("__post_init__")
        if fn is not None and "__post_init__" not in fn.__code__.co_names:
            raise TypeError(
                f"{cls.__name__} 重写了 __post_init__ 却没调 "
                f"super().__post_init__() —— 槽位的类型 / 约束检查在基类里，"
                f"漏了它这个类所有槽位都不再验。\n"
                f"（交叉约束照常在你自己的 __post_init__ 里，只是要先调 "
                f"super().__post_init__()。）"
            )

    def rules(self, meta: dict | None = None) -> tuple:
        """运行期的判据表，按顺序跑；第一个失败的生效。``meta`` = 动态槽当前值。

        基类没有判据（恒等实现）。子类按需给出，**类型判据永远排第一** ——
        后面的判据都假定值已经是这个类型了。
        """
        return ()

    @overload
    def __get__(self, obj: None, objtype: type | None = None) -> T: ...

    @overload
    def __get__(self, obj: object, objtype: type | None = None) -> ConfigItemProxy[T]: ...

    def coerce(self, value: Any, meta: dict | None = None) -> Any:
        """把 ``value`` 规整成本字段允许的**合法值**。基类原样返回。

        这是「内存里那份值永远合法」的唯一实现点：``set`` / ``reset`` / 加载
        三条边界都调它，所以存进 ``self.config``、落进 JSON、广播给子进程、
        派发给订阅者的，**始终是同一个已经规整过的值**。UI 因此不需要再夹一次
        —— 它拿到什么就显示什么，滑块位置和右边数字不会各算各的。

        **老写法零成本**：没有声明 Field 的键在 manager 那侧根本不会走到这里，
        走了也是这个恒等实现，一个字节都不变。

        Args:
            value: 要写入的值。
            meta: 动态元数据槽的**当前值**（``{槽位名: 值}``），静态槽位不在里面；
                ``None`` = 没有动态槽，用 ``self`` 上的声明值。

        Returns:
            规整后的值。

        Raises:
            TypeError / ValueError: 值的**形状**根本不对（不是「超出范围」）。
                抛了就不写，内存保持在调用前的合法状态。
        """
        # 老写法零成本：基类没有判据，一个 if 都不跑。
        for check in self.rules(meta):
            if check.passes(value):
                continue
            if self.policy is Policy.DEFAULT:
                return self.default
            if self.policy is Policy.REPAIR and check.fix is not None:
                value = check.repair(value)
                continue
            # 没有 fix 就修不了 —— 如实拒收，别拿「改不了」去盖住真正的病因。
            raise check.error(check.violation(type(self).__name__, value))
        return value

    def __get__(self, obj: Any = None, objtype: type | None = None) -> Any:
        """属性访问：**类上拿默认值，实例上拿配置项句柄**。

        两个重载分别对应这两种访问，返回值类型也因此不同：

        * ``AppKeys.height`` → ``T``（默认值本身，``500``）；
        * ``cfg.height`` → ``ConfigItemProxy[T]``（.get() / .set() 都能用）。

        为什么要两个重载：声明处写的是 ``IntField`` 对象，但**实例上根本
        不是它** —— ``ConfigDeclareMixin`` 会把这个属性换成
        :class:`~xiaoe_config_manager.config_dot.ConfigItemProxy` 的 property。
        只写一个返回 ``T`` 的话，检查器会以为 ``cfg.height`` 是个 ``int``，
        于是 ``cfg.height.get()`` 被误报。反过来只写代理的话，
        ``AppKeys.height`` 这个"读默认值"的用法就断了。

        Args:
            obj: 访问者。``None`` 表示通过类访问。
            objtype: 所属类（描述符协议的第二个参数，本类不用）。

        Returns:
            类访问返回 :attr:`default`；实例访问返回配置项句柄。

        Note:
            实例访问在运行时**不会**走到这里（property 先一步接管），
            第二个重载只服务类型检查器。
        """
        return self.default


def _live_slot(field: ConfigField, name: str, meta: dict | None) -> Any:
    """取一个槽位的**当前值**：``meta`` 里有就用它，否则用 ``field`` 上声明的。

    槽位写成 Field（动态元数据）时，"声明的值"是那个子 Field 的 ``default``
    —— 不是 Field 对象本身。没有这一步，``meta`` 缺失时会拿着
    ``RangeField(default=[0, 100])`` 去当区间用，形状检查必然炸。

    Args:
        field: 声明处的 Field。
        name: 槽位名。
        meta: 动态槽的当前值表（可能为 ``None``）。

    Returns:
        槽位的当前值（动态槽时是它声明处的默认值）。
    """
    if meta and name in meta:
        return meta[name]
    raw = getattr(field, name)
    if isinstance(raw, ConfigField):
        return raw.default
    return raw


def _decimals_of(step: Any) -> int | None:
    """``step`` 是小数时，它要保留几位。不是小数就是 ``None``。

    Args:
        step: 步进。

    Returns:
        小数位数，或 ``None``。

    Examples:
        >>> _decimals_of(0.01)
        2
        >>> _decimals_of(1)
    """
    if not isinstance(step, float):
        return None
    text = repr(step)
    if "e" in text or "E" in text:      # 1e-05 这种，交给 float 本身
        return None
    return len(text.split(".")[-1]) if "." in text else 0
