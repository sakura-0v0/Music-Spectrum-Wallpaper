"""配置项的具体类型：``BoolField`` / ``IntField`` / ``PathField`` … 十几个类。

每个类只描述**一种值**长什么样：范围、步进、选项、路径模式、日期格式。
判断一个属性该不该放这里：**配一个纯 CLI（不用 xiaoe_ui）时它还会不会被用到**。
会用到就留下（``unit`` / ``start_dir`` / ``check_exists`` 都算）；只有画界面
才用得上的（``btn_text`` / ``placeholder`` / ``dialog_*``）由
:mod:`xiaoe_ui.config.field_ui` 以子类扩展。

依赖方向
--------
本模块从 :mod:`xiaoe_config_manager.config_field_core` 拿机制（``ConfigField``
基类、``MetaSlot`` / ``EncSlot`` 别名、``meta_slot`` 工厂、``_as_range`` 这类
形状工具）。**反向不存在** —— core 不认识这里的任何一个类。

使用侧不需要直接 import 本模块，走 :mod:`xiaoe_config_manager.config_field`。
"""

from __future__ import annotations

from dataclasses import dataclass, field as _dc_field
from typing import Any, Callable, Generic, TypeVar

from xiaoe_config_manager.config_check import (
    Check,
    InRange,
    IsCallable,
    IsIntervalShape,
    IsNonBlank,
    IsNonEmptySeq,
    IsNumber,
    IsOneOf,
    IsStepShape,
    Policy,
    TypeCheck,
)
from xiaoe_config_manager.config_field_core import (
    PATH_MODES,
    ConfigField,
    EncSlot,
    MetaSlot,
    PathMode,
    _as_range,
    _check_step,
    _decimals_of,
    _is_number,
    _live_slot,
    _slot_names_of,
    enc_slot,
    meta_slot,
)

T = TypeVar("T")


class _OnGrid(Check):
    """值落在 ``lo + N*step`` 的格点上；``fix`` = 四舍五入到最近格。

    判据和修复都是 ``__init__`` 里的局部函数（闭包捕获 ``lo`` / ``step``）——
    **不要**存成实例属性：``Check`` 是 frozen dataclass，往上写属性既不合法、
    又会让「这个对象可变吗」变得含糊。
    """

    def __init__(self, lo, step) -> None:
        def run(v) -> bool:
            return (isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and abs(round((v - lo) / step) * step - (v - lo))
                    <= 1e-9 * max(1.0, abs(v)))

        def fix(v):
            return lo + round((v - lo) / step) * step

        super().__init__(
            label=f"落在 {lo} + N*{step} 网格上",
            run=run,
            fix=fix,
        )


class _ColorSeq(TypeCheck):
    """颜色值是分量列表（``list`` / ``tuple``，不是字符串）。"""

    def __init__(self) -> None:
        super().__init__(
            label="[r, g, b] 或 [r, g, b, a] 这样的分量列表",
            run=lambda v: isinstance(v, (list, tuple)) and not isinstance(v, str),
        )


class _ColorLen(Check):
    """分量个数和 ``rgba`` 一致；``fix`` = 补 / 截。"""

    def __init__(self, expect: int, rgba: bool) -> None:
        def run(v) -> bool:
            return len(v) == expect

        def fix(v):
            parts = list(v)
            if len(parts) < expect:
                parts.extend([255 if rgba else 0] * (expect - len(parts)))
            return parts[:expect]

        super().__init__(
            label=f"{expect} 个分量（rgba={rgba}）",
            run=run,
            hint=("rgba=True 是带透明度的那一种，最后一位是 alpha。"
                  if rgba else "rgba=False 是 RGB；要带透明度请写 rgba=True。"),
            fix=fix,
        )


class _ColorInts(TypeCheck):
    """每个分量都是整数（``bool`` 不算）。"""

    def __init__(self) -> None:
        super().__init__(
            label="每项都是整数",
            run=lambda v: all(isinstance(i, int) and not isinstance(i, bool)
                              for i in v),
        )

    def violation(self, name: str, value) -> str:
        for i, item in enumerate(value):
            if isinstance(item, bool) or not isinstance(item, int):
                return (f"颜色分量必须都是 0~255 的整数，第 {i} 个是 "
                        f"{type(item).__name__}：{item!r}。")
        return super().violation(name, value)


class _ColorRange(Check):
    """每个分量都在 0~255；``fix`` = 逐个夹。"""

    def __init__(self) -> None:
        super().__init__(
            label="每个分量都在 0~255",
            run=lambda v: all(0 <= i <= 255 for i in v),
            fix=lambda v: [min(max(i, 0), 255) for i in v],
        )

    def violation(self, name: str, value) -> str:
        for i, item in enumerate(value):
            if isinstance(item, int) and not isinstance(item, bool) \
                    and not 0 <= item <= 255:
                return f"颜色分量必须在 0~255 之间，第 {i} 个是 {item}。"
        return super().violation(name, value)


#: 颜色判据按 ``rgba`` 现建（个数是声明出来的，不是常量）。
_COLOR_SEQ = _ColorSeq()
_COLOR_INTS = _ColorInts()
_COLOR_RANGE = _ColorRange()


class _FieldsTable(TypeCheck):
    """``DictField.fields`` 必须是「键 -> ConfigField」的非空表。

    文案分开三条（不是 dict / 空 / 某一项不对）是因为三种错法的改法完全不同。
    """

    def __init__(self) -> None:
        super().__init__(
            label="dict",
            run=lambda v: isinstance(v, dict) and bool(v)
            and all(isinstance(k, str) and isinstance(s, ConfigField)
                    for k, s in v.items()),
            hint="写成 fields={'名字': PathField(...)}。",
        )

    def violation(self, name: str, value) -> str:
        if not isinstance(value, dict):
            return (
                f"fields 的类型是 dict，实际是 {type(value).__name__}："
                f"{value!r}。写成 fields={{'名字': PathField(...)}}。"
            )
        if not value:
            return "fields 不能为空：DictField 的键是声明出来的，没有键就无从取值。"
        for key, sub in value.items():
            if not isinstance(key, str):
                return (
                    f"fields 的键必须是 str，实际是 {type(key).__name__}：{key!r}。"
                )
            if not isinstance(sub, ConfigField):
                return (
                    f"fields[{key!r}] 必须是 ConfigField，实际是 "
                    f"{type(sub).__name__}：{sub!r}。"
                )
        return super().violation(name, value)


class _ItemIsField(TypeCheck):
    """``ListField.item`` 必须是 :class:`ConfigField` —— 它说明列表里装什么。"""

    def __init__(self) -> None:
        super().__init__(
            label="ConfigField",
            run=lambda v: isinstance(v, ConfigField),
            hint="它说明列表里每一项是什么，比如 item=TextField()、"
                 "item=DictField(fields={...})。",
        )


class _RangeInterval(TypeCheck):
    """``RangeField.default`` 是一个合法区间（``None`` = 还没给，放行）。"""

    def __init__(self) -> None:
        super().__init__(label="(min, max) 二元组", run=self._ok)

    @staticmethod
    def _ok(value) -> bool:
        if value is None:
            return True
        try:
            _as_range(value)
        except ValueError:
            return False
        return True

    def violation(self, name: str, value) -> str:
        try:
            _as_range(value)
        except ValueError as exc:
            return str(exc)
        return super().violation(name, value)


#: 区间某一端的描述里允许出现哪些键。
_END_KEYS = ("label", "desc", "step", "unit")

#: 端点描述缺省值：``label`` 空串 = 「用界面默认的叫法（最低 / 最高）」，
#: ``step`` 为 ``None`` = 「按值的类型推一个」（整数 1、小数 0.01）。
_END_DEFAULTS: dict = {"label": "", "desc": "", "step": None, "unit": ""}


def range_end(value) -> dict:
    """把「区间某一端的描述」补齐成四键 ``{"label", "desc", "step", "unit"}``。

    声明处允许只写**和另一端不一样**的那几项（``{"label": "下限"}``），
    读的一侧一律过这个函数 —— 于是"写一半"和"写全"在消费侧没有区别。

    Args:
        value: 端点描述（可能只写了部分键，也可能是 ``None``）。

    Returns:
        补齐后的新 dict（不就地改传入的那个）。

    Examples:
        >>> range_end({"label": "下限"})
        {'label': '下限', 'desc': '', 'step': None, 'unit': ''}
        >>> range_end(None)
        {'label': '', 'desc': '', 'step': None, 'unit': ''}
    """
    if not value:
        return dict(_END_DEFAULTS)
    return {**_END_DEFAULTS, **value}


class _EndBundle(Check):
    """区间某一端的描述是一个 dict：``{"label", "desc", "step", "unit"}``。

    ``fix`` = 补齐缺的键（部分写入 ``{"label": "下限"}`` 是合法意图，不是漏写）——
    所以这个校验器能同时用在两处：声明期（只看形状）和运行期（``RangeField``
    的 ``coerce``，要补齐）。
    """

    def __init__(self) -> None:
        def run(value) -> bool:
            if value is None:
                return True
            if not isinstance(value, dict):
                return False
            if set(value) - set(_END_KEYS):
                return False
            for key in ("label", "desc", "unit"):
                if key in value and not isinstance(value[key], str):
                    return False
            if value.get("step") is not None:
                try:
                    _check_step(value["step"])
                except ValueError:
                    return False
            return True

        def fix(value):
            if value is None:
                return None
            return {**_END_DEFAULTS, **value}

        super().__init__(
            label='{"label": str, "desc": str, "step": 正数或 None, "unit": str}',
            run=run,
            hint=("一端只写它和另一端不一样的地方，比如 {\"label\": \"下限\"}；"
                  "step=None 表示按值的类型推（整数 → 1，小数 → 0.01）。"),
            fix=fix,
        )

    def violation(self, name: str, value) -> str:
        if not isinstance(value, dict):
            return (f"{name} 的类型是 dict（端点描述），实际是 "
                    f"{type(value).__name__}：{value!r}。"
                    f"写成 {{\"label\": \"最低\"}} 这种。")
        extra = sorted(set(value) - set(_END_KEYS))
        if extra:
            return (f"{name} 里有不认识的键 {extra}。端点描述只认 "
                    f"{list(_END_KEYS)}。")
        for key in ("label", "desc", "unit"):
            if key in value and not isinstance(value[key], str):
                return (f"{name}[{key!r}] 的类型是 str，实际是 "
                        f"{type(value[key]).__name__}：{value[key]!r}。")
        if value.get("step") is not None:
            try:
                _check_step(value["step"])
            except ValueError as exc:
                return f"{name}[step] 不合法：{exc}"
        return super().violation(name, value)


#: 三个只在本模块用的校验器实例 —— 它们的判据要点名 ``ConfigField`` / ``_as_range``，
#: 所以写成类 + 这里的单例，而不是塞进 :mod:`config_check`（那里只放通用的）。
_FIELDS_TABLE = _FieldsTable()
_ITEM_IS_FIELD = _ItemIsField()
_RANGE_INTERVAL = _RangeInterval()
_END_BUNDLE = _EndBundle()


@dataclass(frozen=True, kw_only=True)
class BoolField(ConfigField[bool | None]):
    """开关配置项：**一个真 / 假**。

    值是 ``bool``，不带任何范围或选项 —— 勾选框那个东西就是它。

    **别用 ``ConfigField(default=False)`` 代替它**：``ConfigField`` 的类型参数
    要等检查器从 ``default`` 推，写出来是 ``T``（没有约束），``cfg.开关.get()``
    最终落成 ``Any``。这个类把 ``T`` 固定成 ``bool | None``，注解才是真的。

    Args:
        default: 默认值，``True`` / ``False`` / ``None``。
        title: 行标题。
        desc: 补充说明。

    Examples:
        ::

            enable = BoolField(default=False, title="启用")
            cfg.enable.get()        # -> bool | None
    """


@dataclass(frozen=True, kw_only=True)
class NumberField(ConfigField[T]):
    """数值型配置项的基类：**一个落在区间里的数**。

    一般不直接用，用下面两个子类之一：

    * :class:`IntField` —— 值一定是 ``int``；
    * :class:`FloatField` —— 值一定是 ``float``。

    拆开的理由和 Django 一样：类型是**字段类自己的属性**，不该让检查器
    从 ``default`` 去猜。``IntField(default=3)`` 天然只收整数，
    ``FloatField(default=0.5)`` 天然只收小数，写的人不用额外说明，
    读的人（IDE / CLI）也不用推断。

    范围和步进都必填 —— 少一个就算不出滑块位置（``(value - min) / step``）。

    Args:
        default: 默认值。
        title: 行标题。
        desc: 补充说明。
        range: ``(min, max)``，两个数值且 ``min <= max``。
        step: 正数步进，同时决定显示几位小数（``1`` → 无小数，``0.01`` → 两位）。
        unit: 单位文本（如 ``"px"``），CLI 输出和滑块提示都会用。

    Raises:
        ValueError: ``range`` 不是两个数值、``min > max``、``step`` 不是正数，
            或整数区间配了小数步进。
    """

    #: ``(min, max)``。必填。
    #:
    #: 元数据槽：写成 ``RangeField(default=(0, 100))`` 就变成动态的 ——
    #: ``cfg.<键名>.field.range`` 拿到的是 ``<键名>_range_dynamic_meta`` 这个配置项的代理，
    #: ``.set((0, 200))`` 之后所有绑这个键的控件一起换范围。
    range: MetaSlot[tuple | list] = meta_slot(
        required=True, check=IsIntervalShape())

    #: 步进。必填 —— 决定显示几位小数。
    step: MetaSlot[float | int] = meta_slot(required=True, check=IsStepShape())

    #: 单位文本，如 ``"px"``。元数据槽。
    unit: MetaSlot[str] = ""

    def __post_init__(self):
        """先跑基类的槽位检查，再验**交叉约束**。

        单个槽位的形状（``range`` 是不是二元组、``step`` 是不是正数）已经由
        :meth:`ConfigField.__post_init__` 按注解 + ``check=`` 验完了，这里只管
        「几个槽放一起才成立」的那几条 —— 一元判据表达不了它们。

        这里**不再放过**「``default`` 超出 ``range``」：值的合法化已经下沉到
        manager（:meth:`coerce` 在 set / reset / 加载三处都跑），所以一个
        永远会被夹掉的 ``default`` 是**自相矛盾的声明**，读它的人会以为那就是
        会生效的值。

        槽位写成 Field（动态元数据）时**形状由那个 Field 自己负责**：
        它在构造时就验过自己的 ``default``，本类不再重复验一遍当前值。
        """
        super().__post_init__()
        dynamic = {name for name in _slot_names_of(type(self))
                   if isinstance(getattr(self, name), ConfigField)}
        lo_hi = _as_range(self.range) if "range" not in dynamic else None
        # 整数区间配小数步进：每步都落在整数之间，显示值和实际值必然错位。
        # 任一边是动态的就跳过 —— 那条约束要等运行时的真值才知道成不成立。
        if lo_hi is not None and "step" not in dynamic:
            int_range = all(isinstance(v, int) and not isinstance(v, bool)
                            for v in lo_hi)
            int_step = isinstance(self.step, int) and not isinstance(self.step, bool)
            if int_range and not int_step:
                raise ValueError(
                    f"range={self.range} 是整数区间，step={self.step!r} 却是小数 —— "
                    f"滑块会停在整数之间。要小数请把 range 也写成小数"
                    f"（如 (0.0, 1.0)），或者改用 FloatField。"
                )
        self._check_default_kind()
        self._check_default_in_range(lo_hi, dynamic)

    def _check_default_in_range(self, lo_hi: tuple | None, dynamic: set) -> None:
        """``default`` 必须落在 ``range`` 里、且能对到 ``step`` 网格上。

        两条任一不满足都是**声明自相矛盾** —— ``coerce`` 会把它改掉，于是
        读者看到的默认值根本不是会生效的那个。

        Args:
            lo_hi: 规范化后的 ``(lo, hi)``；``None`` = ``range`` 是动态的，验不了。
            dynamic: 哪些槽位是动态的（动态的 ``step`` 也验不了）。

        Raises:
            ValueError: ``default`` 越界，或落在网格外。
        """
        if self.default is None or lo_hi is None:
            return
        lo, hi = lo_hi
        if self.default < lo or self.default > hi:
            raise ValueError(
                f"default={self.default} 落在 range={lo_hi} 之外。"
                f"这个值一写进去就会被夹成 {lo if self.default < lo else hi}，"
                f"所以它不是一个真正生效的默认值。要么改 default，要么放宽 range。"
            )
        if "step" in dynamic:
            return
        step = self.step
        if not _is_number(step) or step <= 0:
            return
        k = round((self.default - lo) / step)
        snapped = lo + k * step
        if abs(snapped - self.default) > 1e-9 * max(1.0, abs(self.default)):
            raise ValueError(
                f"default={self.default} 不在 range={lo_hi} / step={step} 的网格上："
                f"滑块只能停在 {lo} + N*{step}，最近的是 {snapped}。"
                f"写一个滑块表达不了的值，界面和配置就会各显示各的。"
            )

    def _check_default_kind(self) -> None:
        """子类实现：这个类的值必须是哪种数。

        基类不限制（``int`` / ``float`` 都收）。
        """

    policy = Policy.REPAIR

    def rules(self, meta: dict | None = None) -> tuple:
        """类型 → 区间 → 网格，三条都**修得了**，所以策略是 :attr:`Policy.REPAIR`。

        顺序不能换：网格判据假定值已经在区间内了（``hi`` 本身不在格上时，
        先对格会跑到区间外面去）。

        Args:
            meta: 动态槽的当前值（``{"range": (0, 200), "step": 0.5}``）。

        Returns:
            三条判据。
        """
        lo, hi = _as_range(_live_slot(self, "range", meta))
        step = _live_slot(self, "step", meta)
        _check_step(step)
        return (
            IsNumber(error=TypeError),
            InRange(lo, hi),
            _OnGrid(lo, step),
        )

    def coerce(self, value: Any, meta: dict | None = None) -> Any:
        """跑判据（夹紧 / 对齐）+ 按 ``step`` 的小数位归一。

        ``None`` 原样放行 —— 它是「没设」，不是「越界」。

        Args:
            value: 要写入的值。
            meta: 动态槽的当前值。

        Returns:
            规整后的数值。

        Raises:
            TypeError: 值的类型不是数（``bool`` 也不算）。
            ValueError: 动态 ``range`` / ``step`` 此刻的形状不合法 —— 运行时
                元数据是扫出来的，它坏了要当场叫停而不是猜一个数出来。
        """
        if value is None:
            return value
        lo, hi = _as_range(_live_slot(self, "range", meta))
        step = _live_slot(self, "step", meta)
        value = super().coerce(value, meta)

        float_mode = isinstance(step, float) or isinstance(value, float) \
            or isinstance(lo, float) or isinstance(hi, float)
        if float_mode:
            decimals = _decimals_of(step)
            if decimals is not None:
                return round(float(value), decimals)
            return float(value)
        return int(value)


@dataclass(frozen=True, kw_only=True)
class IntField(NumberField[int | None]):
    """整数配置项：值一定是 ``int``。

    ``step`` 必须是整数（不能是 ``0.5``），否则滑块会停在整数之间。

    Args:
        default / title / desc / range / step / unit: 见 :class:`NumberField`。

    Examples:
        ::

            height = IntField(default=500, range=(0, 1080), step=1, unit="px")
            cfg.height.get()        # -> int
    """

    def __post_init__(self):
        """先跑基类的形状检查，再要求 ``step`` 和 ``default`` 都是整数。

        ``step`` 写成 Field（动态）时不查 —— 运行时那个值才决定它是 int 还是
        float，声明期无从判断。
        """
        super().__post_init__()
        if not isinstance(self.step, ConfigField) and not (
            isinstance(self.step, int) and not isinstance(self.step, bool)
        ):
            raise ValueError(
                f"IntField 的 step 必须是整数，实际是 {self.step!r}。"
                f"要小数步进请改用 FloatField。"
            )
        self._check_default_kind()

    def _check_default_kind(self) -> None:
        """``default`` 必须是整数（``None`` = 没给，放行）。"""
        if self.default is None:
            return
        if isinstance(self.default, bool) or not isinstance(self.default, int):
            raise ValueError(
                f"IntField 的 default 必须是整数，实际是 "
                f"{type(self.default).__name__}：{self.default!r}。"
                f"要小数请改用 FloatField。"
            )


@dataclass(frozen=True, kw_only=True)
class FloatField(NumberField[float | None]):
    """小数配置项：值一定是 ``float``。

    ``range`` 建议写成小数（``(0.0, 1.0)``）；写整数区间配小数步进会被拦。

    Args:
        default / title / desc / range / step / unit: 见 :class:`NumberField`。

    Examples:
        ::

            opacity = FloatField(default=0.85, range=(0.0, 1.0), step=0.01)
            cfg.opacity.get()       # -> float
    """

    def __post_init__(self):
        """先跑基类的形状检查，再要求 ``default`` 是小数（或整数，会按小数存）。"""
        super().__post_init__()
        self._check_default_kind()

    def _check_default_kind(self) -> None:
        """``default`` 必须是数（整数也接受 —— 它是"可以写成小数的值"）。

        ``default=1`` 在 FloatField 上是合法的（就是 ``1.0``），所以这里只
        排除非数值，不强制 ``isinstance(x, float)``。
        """
        if self.default is None:
            return
        if isinstance(self.default, bool) or not isinstance(self.default, (int, float)):
            raise ValueError(
                f"FloatField 的 default 必须是数字，实际是 "
                f"{type(self.default).__name__}：{self.default!r}。"
            )


@dataclass(frozen=True, kw_only=True)
class ChoiceField(ConfigField[T | None]):
    """从固定选项里挑一个。

    ``store_index`` 决定配置里存的是**索引**还是**原始值** —— 同一个下拉框，
    存 ``2`` 和存 ``"选项B"`` 是两种不同的数据。

    Args:
        default: 默认值。
        title: 行标题。
        desc: 补充说明。
        options: 候选项，非空序列。空下拉框的选中项索引是 -1。
        store_index: ``True`` 存索引（``int``）；``False`` 存选项本身的值。

    Raises:
        ValueError: ``options`` 是字符串（多半忘了逗号）、为空，
            或 ``store_index`` 不是 bool。
    """

    #: 候选项。必填。
    #:
    #: 元数据槽：写成 ``ListField(default=[...], item=TextField())`` 时选项变成
    #: 动态的 —— ``cfg.<键名>.field.options`` 是 ``<键名>_options_dynamic_meta`` 的代理。
    #: 这时的选项集合来自运行时（设备列表 / 曲库 / 可用音色），启动扫描后
    #: ``.set(...)`` 一次，所有绑这个键的下拉框一起换候选。
    #:
    #: 动态选项**必须** ``store_index=False``：索引不是身份，候选集一变，
    #: 存下来的 ``3`` 就可能从「扬声器」变成「耳机」。
    options: MetaSlot[tuple | list] = meta_slot(
        required=True, check=IsNonEmptySeq())

    #: ``True`` = 配置里存索引；``False`` = 存原始值。
    #:
    #: **编码槽**：它决定配置里那份数据怎么编码，改它等于换一种存法，
    #: 那是数据迁移问题，不是运行时旋钮。
    store_index: EncSlot[bool] = False

    def __post_init__(self):
        """先跑基类，再验**交叉约束**：动态 ``options`` 不能配 ``store_index``。

        单个槽的形状（``options`` 是非空序列、``store_index`` 是 bool）已由基类
        按注解 + ``check=`` 验完，这里只剩两个槽放一起才成立的那一条。
        """
        super().__post_init__()
        if isinstance(self.options, ConfigField) and self.store_index:
            raise ValueError(
                f"动态 options（options 写成了 {type(self.options).__name__}）"
                f"不能配 store_index=True：索引不是身份，候选集一变，"
                f"存下来的数字就可能指向另一个选项。请改用 store_index=False"
                f"（存选项本身的值）。"
            )

    policy = Policy.DEFAULT

    def rules(self, meta: dict | None = None) -> tuple:
        """只有一条判据：值在候选里。

        它**没有** ``fix`` —— 合法落点取决于「``default`` 还在不在候选里」，
        那是 ``options`` 与 ``default`` 的交叉事实，一元判据表达不了。所以本类
        覆写 :meth:`coerce`，策略仍是 :attr:`Policy.DEFAULT`。
        """
        return (IsOneOf(_live_slot(self, "options", meta),
                        hint="不在候选里就归默认值。"),)

    def coerce(self, value: Any, meta: dict | None = None) -> Any:
        """不在候选里就归 ``default``（默认值也不在候选里就归第一项）。

        这条是动态选项的必要配套：扫描完发现这台机器没有上次存的那个设备，
        「那个设备」就没有意义了，留着只会让下拉框显示成第一项、配置里却还是
        个不存在的名字。**归到 ``default``** 让两份重新一致。

        ``store_index`` 模式下按索引判：越界或不是整数就归默认索引
        （``options`` 里第一项的位置），也就是 ``0``。

        Args:
            value: 要写入的值。
            meta: 动态槽的当前值（``{"options": [...]}``）。

        Returns:
            合法的候选值（或默认值）。

        Raises:
            ValueError: 动态 ``options`` 此刻是坏的（不是序列 / 为空）。
        """
        opts = _live_slot(self, "options", meta)
        if isinstance(opts, str) or not isinstance(opts, (list, tuple)):
            raise ValueError(
                f"{type(self).__name__} 的 options 必须是序列，实际是 "
                f"{type(opts).__name__}：{opts!r}。"
            )
        if not opts:
            raise ValueError(
                f"{type(self).__name__} 的 options 此刻是空的 —— 没有可归的默认值。"
            )
        if self.store_index:
            if isinstance(value, int) and not isinstance(value, bool) \
                    and 0 <= value < len(opts):
                return value
            return 0
        if value in opts:
            return value
        if self.default is not None and self.default in opts:
            return self.default
        return opts[0]


@dataclass(frozen=True, kw_only=True)
class ColorField(ConfigField[list[int] | None]):
    """颜色配置项：**一个由分量组成的颜色**。

    ``rgba`` 是数据形状：``False`` 存三个分量（RGB），``True`` 存四个
    （RGBA，最后一个是 alpha）。``default`` 的分量个数必须和它一致，否则
    下游按 ``rgba`` 取分量时会多丢少补，颜色不对但不报错。

    值是 **list**（``[r, g, b]``），不是 tuple —— 配置值只支持 JSON 能表达的
    类型，列表才是落盘再读回来还长得一样的那一种。

    Args:
        default: RGB 或 RGBA 分量列表，如 ``[255, 0, 0]``；``None`` = 没给。
        title: 行标题。
        desc: 补充说明。
        rgba: 值是否带透明度（4 个分量 vs 3 个）。

    Raises:
        ValueError: ``rgba`` 不是 bool；``default`` 不是序列、分量不是
            0~255 的整数、或个数和 ``rgba`` 对不上。

    Note:
        按钮上的提示文字不在这里（CLI 没有按钮），见
        :class:`xiaoe_ui.config.field_ui.ColorOptions`。
    """

    #: 值是否带 alpha。
    rgba: EncSlot[bool] = False

    def __post_init__(self):
        """先跑基类，再验 ``default`` 和 ``rgba`` 的**交叉约束**。

        ``rgba`` 的类型已由基类按注解验完；这里只剩「分量个数和 ``rgba`` 一致」
        这一条 —— 它是本类存在的理由，而且只有两个槽放一起才成立。

        注意这里**不检查颜色好不好看**（那不归 Field 管），只检查它是不是
        一个该形状的颜色。
        """
        super().__post_init__()
        if self.default is None:
            return                       # 没给默认值，不涉及形状

        value = self.default
        if isinstance(value, str) or not isinstance(value, (list, tuple)):
            raise ValueError(
                f"颜色的类型是 [r, g, b] 或 [r, g, b, a] 这样的分量列表，"
                f"实际是 {type(value).__name__}：{value!r}。"
                f"字符串颜色（如 \"#ff0000\"）不在这里接受 —— 存的是分量。"
            )

        expect = 4 if self.rgba else 3
        if len(value) != expect:
            raise ValueError(
                f"rgba={self.rgba} 要求 {expect} 个分量，"
                f"但 default 给了 {len(value)} 个：{value!r}。"
                + (
                    "（rgba=True 是带透明度的那一种，最后一位是 alpha。）"
                    if self.rgba else
                    "（rgba=False 是 RGB；要带透明度请写 rgba=True。）"
                )
            )

        for i, item in enumerate(value):
            if isinstance(item, bool) or not isinstance(item, int):
                raise ValueError(
                    f"颜色分量必须是 0~255 的整数，第 {i} 个是 "
                    f"{type(item).__name__}：{item!r}。"
                )
            if not 0 <= item <= 255:
                raise ValueError(
                    f"颜色分量必须在 0~255 之间，第 {i} 个是 {item}。"
                )

    policy = Policy.REPAIR

    def rules(self, meta: dict | None = None) -> tuple:
        """四层判据：是分量列表 → 个数对 → 每项整数 → 每项 0~255。

        后三条都**修得了**（补/截、夹紧），所以策略是 :attr:`Policy.REPAIR`。
        颜色分量越界在显示上是灾难（Qt 会把它当未定义行为），而夹紧是无损的
        —— ``300`` 和 ``255`` 肉眼看不出区别，用户不会因此困惑。
        """
        expect = 4 if self.rgba else 3
        return (
            _COLOR_SEQ,
            _ColorLen(expect, self.rgba),
            _COLOR_INTS,
            _COLOR_RANGE,
        )

    def coerce(self, value: Any, meta: dict | None = None) -> Any:
        """跑判据（补 / 截分量、夹到 0~255），返回 ``list``（和落盘形状一致）。

        Args:
            value: 要写入的值。
            meta: 没用（颜色没有动态槽）。

        Returns:
            规整后的分量列表。

        Raises:
            ValueError: 值的形状不是「一组分量」（字符串颜色那种）。
        """
        if value is None:
            return value
        return list(super().coerce(value, meta))


@dataclass(frozen=True, kw_only=True)
class TextField(ConfigField[str | None]):
    """文本配置项：**一个字符串**。

    ``value_type`` 决定配置里存的是 ``str`` 还是数字 —— 它是值的类型，
    不是输入时的检查。

    Args:
        default: 默认值。
        title: 行标题。
        desc: 补充说明。
        value_type: 把输入框里的字符串转成什么。``str``（默认）存字符串；
            ``int`` / ``float`` 存数字。也可以是自定义的可调用对象。

    Raises:
        ValueError: ``value_type`` 不是可调用的。

    Note:
        ``placeholder``（框里那行灰字）不在这里，见
        :class:`xiaoe_ui.config.field_ui.TextOptions`。
    """

    #: 把输入文本转成什么类型（决定 config 里存 str 还是 int/float）。
    value_type: EncSlot[Callable[[str], Any]] = enc_slot(
        str,
        check=IsCallable(
            hint="value_type 决定 config 里存字符串还是数字。",
        ),
    )


@dataclass(frozen=True, kw_only=True)
class DateField(ConfigField[str | None]):
    """日期配置项：**一个按固定格式序列化的时间点**。

    配置里存的是按 ``fmt`` 转出来的字符串，所以它决定值的形状而不是外观：
    ``"2025-01-01"`` 和 ``"2025/01/01"`` 是两个不同的值，下游按它解析回来。
    格式一变，老配置就读不出来了。

    Args:
        default: 默认值（按 ``fmt`` 格式化的字符串，或空串）。
        title: 行标题。
        desc: 补充说明。
        fmt: 日期格式串，如 ``"yyyy-MM-dd"`` / ``"yyyy/MM/dd HH:mm"``。

    Raises:
        ValueError: ``fmt`` 不是非空、非全空白的字符串。
    """

    #: Qt 日期格式串（同时决定 config 里那个字符串的形状）。
    fmt: EncSlot[str] = enc_slot(
        "yyyy-MM-dd",
        check=IsNonBlank(
            hint="空格式串会让 Qt 转出空字符串 —— 配置里存的就永远是 \"\"。",
        ),
    )


@dataclass(frozen=True, kw_only=True)
class ImageField(ConfigField[str | None]):
    """图片配置项：**一张图片的文件地址**。

    比 :class:`PathField` 收窄的地方是语义：这里明确「要一个**文件**」并且
    当图片用，所以没有 ``mode``。

    后缀只由 :attr:`file_filter` 表达，**不校验**：能加载哪些格式取决于运行时
    那一侧的图像后端，我们没有立场比它更严格。

    Args:
        default: 默认值（图片路径字符串，或 ``None`` 表示没设）。
        title: 行标题。
        desc: 补充说明。
        file_filter: 文件选择器的过滤器，默认是常见图片后缀。
            要加格式就往里加（如 ``"*.webp"``）。
        start_dir: 选择器的起始目录；空 = 用当前路径所在目录。

    Raises:
        ValueError: ``file_filter`` / ``start_dir`` 不是字符串，
            或 ``file_filter`` 是空白。

    Note:
        预览区相关（``empty_img_text`` / ``size``）不在这里，见
        :class:`xiaoe_ui.config.field_ui.ImageOptions`。
    """

    #: 文件选择器过滤器（哪些后缀算图片）。
    file_filter: EncSlot[str] = enc_slot(
        "图片 (*.png *.jpg *.jpeg *.bmp *.gif)",
        check=IsNonBlank(
            hint="空过滤器会列出所有文件，和「这个键存的是一张图片」自相矛盾。",
        ),
    )

    #: 选择器的起始目录；空 = 用当前路径所在目录。
    start_dir: EncSlot[str] = ""


@dataclass(frozen=True, kw_only=True)
class PathField(ConfigField[str | None]):
    """路径配置项：**这个地址是什么东西**。

    ``mode`` / ``file_filter`` / ``start_dir`` / ``check_exists`` 描述取值方
    对它的期待（要文件夹还是文件、只要 .exe、从哪找、允许还不存在）。
    给错就会拿到一个当时不该出现的地址，而且往往在很远的地方才炸。

    路径内容本身不检查（允许用户手输）。``mode`` 被限定在 :data:`PathMode`
    的定义域里 —— 那是类型，不是「这个值好不好」。

    Args:
        default: 默认值（一个路径字符串）。
        title: 行标题。
        desc: 补充说明。
        mode: ``"file"`` 选已存在的文件 / ``"dir"`` 选目录 /
            ``"save"`` 选要写入的位置。
        file_filter: 文件过滤器，如 ``"程序 (*.exe)"``；``dir`` 模式忽略。
        start_dir: 选择器的起始目录；空则用当前路径所在目录。
        check_exists: 是否要求路径**现在就存在**。要选还没创建的目录/文件时
            传 ``False``。

    Raises:
        ValueError: ``mode`` 不在 :data:`PATH_MODES` 里，或某个槽的类型不对。

    Note:
        对话框外观（``placeholder`` / ``icon`` / ``dialog_*``）不在这里，
        见 :class:`xiaoe_ui.config.field_ui.PathOptions`。

    Examples:
        ::

            class AppKeys(ConfigKeysBase):
                game_dir = PathField(
                    default="", mode="dir", check_exists=False,
                    title="游戏目录", desc="存档和截图都存在这里",
                )
    """

    #: 取值模式：选文件 / 选目录 / 选保存位置（类型是 :data:`PathMode`）。
    mode: EncSlot[PathMode] = enc_slot(
        "file",
        check=IsOneOf(
            PATH_MODES, article="三选一",
            hint="file=选已存在的文件，dir=选目录，save=选要写入的位置。",
        ),
    )

    #: 文件过滤器；``dir`` 模式忽略。
    file_filter: EncSlot[str] = "所有文件 (*)"

    #: 选择器起始目录；空 = 用当前路径所在目录。
    start_dir: EncSlot[str] = ""

    #: 是否要求路径现在就必须存在。
    check_exists: EncSlot[bool] = True


@dataclass(frozen=True, kw_only=True)
class DictField(ConfigField[dict | None]):
    """字典配置项：**固定几个键，每个键各是一种类型**。

    键是写死的，不是自由字典：``fields`` 声明的就是它的 schema，键顺序也按
    声明顺序。

    Args:
        default: 默认值（一个 dict）；``None`` = 没给。
        title: 行标题。
        desc: 补充说明。
        fields: ``{键名: ConfigField}``，键固定、顺序固定。

    Raises:
        ValueError: ``fields`` 不是 dict、为空，或其中某项不是
            :class:`ConfigField`。

    Examples:
        ::

            addr = DictField(fields={
                "path": PathField(mode="dir"),
                "port": NumberField(range=(1, 65535), step=1),
            })
    """

    #: ``{键名: ConfigField}``。必填 —— 空字典等于"没有键"。
    fields: EncSlot[dict] = enc_slot(None, check=_FIELDS_TABLE)

    @property
    def keys(self) -> list:
        """键名列表，按声明顺序。"""
        return list(self.fields)

    def new_item(self) -> dict:
        """新增一整条时的初值：每个键各自取自己 Field 的默认值。

        这是 ``DictField`` 里子字段 ``default`` 的唯一用途 —— 决定**新加的一条**
        长什么样，和这个键当前有几条无关::

            DictField(fields={
                "path": PathField(default=""),
                "port": NumberField(default=8080, range=(1, 65535), step=1),
            }).new_item()      # {"path": "", "port": 8080}

        子字段本身也是容器时（``DictField`` / ``ListField``）会继续往里递归，
        所以嵌套的默认值不会丢。
        """
        out = {}
        for key, sub in self.fields.items():
            maker = getattr(sub, "new_item", None)
            out[key] = maker() if callable(maker) else sub.default
        return out


@dataclass(frozen=True, kw_only=True)
class ListField(ConfigField[list[T] | None], Generic[T]):
    """列表配置项：**一串同类型的东西**。

    ``default`` 和 ``item`` 里的默认值是**两回事**，容易混：

    * ``default`` —— 这个键**初始有几项**（一般是空列表）；
    * ``item`` —— 每次**新增一项**时，那一项的初值从这里的 ``default`` 来。

    所以 ``item`` 必填：它说明"往里加什么"。想知道新加的一项长什么样看
    ``item.default``；想知道现在列表里有什么看这个键的值。

    ``item`` 也可以是 :class:`DictField` —— 那时列表里装的是固定几个键的字典
    （``L3List`` 期望的正是这个形状）::

        paths = ListField(
            default=[],
            item=DictField(fields={"path": PathField(mode="file")}),
        )

    Args:
        default: 初始值（一个 list）；``None`` = 没给。
        title: 行标题。
        desc: 补充说明。
        item: 每一项是什么，必须是 :class:`ConfigField`。

    Raises:
        ValueError: ``item`` 不是 :class:`ConfigField`。

    Examples:
        ::

            tags = ListField(default=["常用"], item=TextField())
            ports = ListField(item=NumberField(range=(1, 65535), step=1))
    """

    #: 每一项是什么（编码槽：它说明列表的 schema，不是运行时旋钮）。
    item: EncSlot[ConfigField] = enc_slot(None, check=_ITEM_IS_FIELD)

    def new_item(self) -> Any:
        """新增一项时的初值 —— 一行长什么样，由 ``item`` 决定。

        * ``item=DictField(...)`` → 按每个键的默认值拼出整条；
        * ``item=TextField(default="x")`` → ``"x"``；
        * ``item=ListField(...)`` → ``[]``（列表里的一行本身又是一个列表）。

        这也是 ``item`` 必填的原因：没有它，新增的一行不知道该填什么。
        """
        # 嵌套列表：新的一行是一个空列表，不是内层元素的初值
        if isinstance(self.item, ListField):
            return []
        maker = getattr(self.item, "new_item", None)
        return maker() if callable(maker) else self.item.default


#: 渐变色每一项的形状（``GradientField`` 自动填进 ``item``）。
_GRADIENT_STOP = DictField(fields={
    "pos": NumberField(default=0.0, range=(0.0, 1.0), step=0.01),
    "color": ColorField(default=[0, 0, 0, 255], rgba=True),
})


@dataclass(frozen=True, kw_only=True)
class GradientField(ListField[dict | None]):
    """渐变色配置项：**一串色标**，每项固定是 ``{"pos", "color"}``。

    ``pos`` 是 0~1 的位置，``color`` 是 ``(r, g, b, a)`` 四元组。两个键由本类
    固定，不用手写 :class:`DictField`。

    Args:
        default: 初始色标列表；``None`` = 没给。
        title: 行标题。
        desc: 补充说明。

    Examples:
        ::

            bg = GradientField(default=[
                {"pos": 0.0, "color": (255, 255, 255, 255)},
                {"pos": 1.0, "color": (0, 0, 0, 255)},
            ])
    """

    def __post_init__(self):
        """先填好固定的 ``item``，再走 ``ListField`` 的检查。"""
        if self.item is None:
            object.__setattr__(self, "item", _GRADIENT_STOP)
        super().__post_init__()


@dataclass(frozen=True, kw_only=True)
class RangeEndField(ConfigField[dict | None]):
    """区间**某一端**的描述 —— :class:`RangeField` 的 ``low`` / ``high`` 用它。

    值是**一个 dict**，四个键各自管一件事：

    ===========  ==========================================================
    键           含义
    ===========  ==========================================================
    ``label``    这一端在界面上叫什么（空串 = 用默认的「最低」/「最高」）
    ``desc``     这一端单独的一句话说明
    ``step``     这一端自己的步进；``None`` = 跟整个区间一起按值类型推
    ``unit``     这一端数值的单位文本（只进提示，不进数字框）
    ===========  ==========================================================

    为什么是 dict 而不是又开四个槽位：这四项是**同一个东西的四个侧面**，
    它们要一起变（换一端的口径 = 一次换完），而且这个值是 ``RangeField``
    里的一个槽位 —— 槽位里再放一层 Field 只会让人问"这层怎么读"。
    ``coerce`` 会把缺失的键补齐，所以写一半是合法的::

        low={"label": "下限"}       # desc / step / unit 自动补

    它也可以是**动态元数据**：``low=RangeEndField(default={...})`` 时自动
    多出一个配置键 ``<区间键>_low_dynamic_meta``，改它等于换这一端的叫法。

    Args:
        default: 端点描述（dict）；``None`` = 全部用默认值。
        title: 这个 Field 自己的标题（一般不写，端点没有独立标题）。
        desc: 这个 Field 自己的说明（同上）。
    """

    policy = Policy.REPAIR

    def __post_init__(self):
        """先跑基类的槽位检查，再把 ``default`` 补齐成四键。

        生成的配置键取的是子 Field 的 ``default``（见
        ``config_dot._expand_field_meta``），所以它必须已经是消费侧能直接读的
        形状 —— 不然 ``cfg.<区间键>_low_dynamic_meta.get()`` 会给出一个只有
        一半键的 dict。
        """
        super().__post_init__()
        object.__setattr__(self, "default", range_end(self.default))

    def rules(self, meta: dict | None = None) -> tuple:
        """一条判据：是不是端点描述的形状。``fix`` = 补齐缺的键。"""
        return (_END_BUNDLE,)

    def coerce(self, value: dict | None, meta: dict | None = None) -> dict:
        """跑判据（缺键补齐 / 多余键报错）+ 归一成四键 dict。

        Args:
            value: 端点描述（可能只写了部分键）。
            meta: 动态槽的当前值（本类没有动态槽，忽略）。

        Returns:
            补齐后的 dict。

        Raises:
            ValueError: 键名不认识，或某一项类型不对（``step`` 非正数等）。
            多余的键**不修** —— "拼错的键"和"少写的键"是两回事，前者要人改。
        """
        value = super().coerce(value, meta)
        return range_end(value)


@dataclass(frozen=True, kw_only=True)
class RangeField(ConfigField[list]):
    """``[min, max]`` 区间 —— 槽位 ``NumberField.range`` 的动态版本。

    它只在那个位置上用得上：:class:`NumberField` 的 ``range`` 写成
    ``RangeField(default=(0, 100))`` 时，区间就变成运行时可改的配置项
    （``cfg.<键名>_range_dynamic_meta``，``cfg.<键名>.field.range`` 指向它）。
    **不要拿它当普通配置项的值类型** —— 想存一个区间当数据请用
    :class:`ListField`，那个没有 ``min <= max`` 的约束。

    ``default`` 收 ``tuple`` 也收 ``list``，但存下来统一是 **list** ——
    配置值只支持 JSON 能表达的类型，tuple 落盘回来就变成 list，形状必须一开始
    就一致。消费侧一律 ``lo, hi = value`` 拆，两种都能拆。

    Args:
        default: 初始区间，``(min, max)`` 两个数且 ``min <= max``。
        title: 行标题。
        desc: 补充说明。
        bounds: 这个区间允许落在的大区间。``None`` = 不声明。
        low / high: 两端的描述（``label`` / ``desc`` / ``step`` / ``unit``）。
        follow: 两个端互相越界时怎么办。

    Raises:
        ValueError: ``default`` 不是二元组、元素不是数、或 ``min > max``
            （和普通 ``range=`` 用同一条判据，见 ``_as_range``），
            或运行时 ``.set()`` 给的新区间形状不对。

    Examples:
        ::

            volume = IntField(
                default=50,
                range=RangeField(default=(0, 100)),
                step=1,
            )
            cfg.volume.field.range.set((0, 200))     # 滑块范围跟着变
    """

    #: 初始区间。声明处**收 tuple 也收 list**，存下来统一是 list。
    #:
    #: 这里重声明一遍只是为了注解：父类写的是 ``T | None``（对
    #: :class:`ConfigField` 来说 ``T`` 就是 ``list``），而本类明确接受
    #: ``(0, 100)`` 这种 tuple —— 不重声明的话，文档主推的写法会被检查器标黄。
    default: EncSlot[tuple | list | None] = enc_slot(None, check=_RANGE_INTERVAL)

    #: **可动范围**：这个区间本身允许落在哪个大区间里。
    #:
    #: 只给「要拿两个柄分别调上下限」的界面用（:class:`~xiaoe_ui.RangeItem`）
    #: —— 两个柄共用这一个定义域。``None`` = 不声明，界面拿不到定义域会当场
    #: 报错（不猜一个"大概的范围"）。
    bounds: MetaSlot[tuple | list | None] = meta_slot(
        None, check=_RANGE_INTERVAL)

    #: **低端的描述**：``{"label": "最低", "desc": "…", "step": 1, "unit": "%"}``。
    #:
    #: 只写和另一端不一样的那几项即可，其余按 :data:`_END_DEFAULTS` 补。空串
    #: ``label`` = 用界面默认的叫法。``None`` = 两项都不写，全用默认。
    #:
    #: 它是一个 dict 而不是又开四个槽位：这四项是同一个东西的四个侧面。
    #: 想让它可运行时改，写 ``low=RangeEndField(default={"label": "下限"})``
    #: 即可 —— 元数据槽照常支持。
    low: MetaSlot[dict | None] = meta_slot(None, check=_END_BUNDLE)

    #: **高端的描述**。形状与 :attr:`low` 完全一致。
    high: MetaSlot[dict | None] = meta_slot(None, check=_END_BUNDLE)

    #: **两端撞在一起时谁让路**。
    #:
    #: ``False``（默认）= 阻止：拖低端到高端那儿就停住，高端不动。
    #: ``True`` = 随动：拖着低端越过高端的值，高端被一起推着走。
    follow: MetaSlot[bool] = False

    def __post_init__(self):
        """先跑基类，再验「必须给 default」并规范化成 list。

        形状（是不是 (min, max)）已由 ``check=_RANGE_INTERVAL`` 验完 ——
        声明期和运行期是**同一条判据**。这里补的是两件基类管不了的事：
        「必须给」（它是 ``None`` 也算"形状对"），以及 tuple → list。
        """
        super().__post_init__()
        if self.default is None:
            raise ValueError(
                "RangeField 必须给 default：区间没有「随便一个」默认值，"
                "它同时也是 reset 的目标。写 RangeField(default=(0, 100))。"
            )
        # 规范化成 list：tuple 落盘回来会变成 list，形状必须一开始就一致。
        object.__setattr__(self, "default", list(_as_range(self.default)))
        if isinstance(self.bounds, ConfigField):
            # bounds 自己也是动态的（「元数据的元数据的元数据」）—— 此刻手里
            # 是那个子 Field，不是值；跨槽位校对要等运行时 ``coerce``。
            return
        if self.bounds is None:
            return
        object.__setattr__(self, "bounds", list(_as_range(self.bounds)))
        # 跨槽位约束：默认区间必须落在可动范围里，否则滑块一建出来就有一端
        # 顶在界外 —— 声明处写死的东西没有「运行时再修」的余地。
        b_lo, b_hi = self.bounds
        lo, hi = self.default
        if lo < b_lo or hi > b_hi:
            raise ValueError(
                f"RangeField 的 default={tuple(self.default)} 超出了 "
                f"bounds={tuple(self.bounds)}。bounds 是这个区间允许落在的大区间，"
                f"默认值必须在它里面。改 default，或者把 bounds 放宽。"
            )

    policy = Policy.RAISE

    def rules(self, meta: dict | None = None) -> tuple:
        """一条判据：是不是 ``(min, max)``。

        策略是 :attr:`Policy.RAISE`，**故意不修** —— 区间是元数据，不是数据，
        「``(300, 200)`` 该变成什么」没有合理答案（夹到哪一端都不对）。
        声明期和运行期是同一条判据，同一个文案。
        """
        return (_RANGE_INTERVAL,)

    def coerce(self, value: Any, meta: dict | None = None) -> Any:
        """运行时写进来的新区间：验形状 + 转成 list（声明了 bounds 还要验在内）。

        Args:
            value: 要写入的区间（``(lo, hi)`` 或 ``[lo, hi]``）。
            meta: 动态槽的当前值（``bounds`` 自己不动态时没用）。

        Returns:
            规范化后的 ``list``。

        Raises:
            ValueError: 不是两个数、``min > max``，或者落在 ``bounds`` 外面。
        """
        super().coerce(value, meta)
        lo, hi = _as_range(value)
        bounds = _live_slot(self, "bounds", meta)
        if bounds is not None:
            b_lo, b_hi = _as_range(bounds)
            if lo < b_lo or hi > b_hi:
                raise ValueError(
                    f"区间 {list(_as_range(value))} 超出了 bounds="
                    f"{list(_as_range(bounds))}：bounds 是这个区间允许落在的大区间，"
                    f"写入的新区间必须在它里面。"
                )
        return list(_as_range(value))

