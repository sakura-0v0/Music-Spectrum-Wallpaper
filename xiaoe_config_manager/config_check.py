"""校验器：一个值合不合法（:class:`Check`），以及不合法怎么办（:class:`Policy`）。

为什么单独一个模块
------------------
声明期和运行期验的是**同一件事**：某个位置上的那个值对不对。区别只在
「不合法时能做什么」——

* 声明期的值写死在代码里，错了就是写错了 → 只能**拒收**（``Policy.RAISE``）；
* 运行期的值来自用户 / 文件 / 子进程，不能拒收 → 夹紧、对网格、归默认
  （``Policy.REPAIR`` / ``Policy.DEFAULT``）。

所以判据（``Check``）是两边共用的那一半，策略（``Policy``）是随位置不同的那一半。
把它俩混在一起，就会出现「``coerce`` 里到处是 if，同一句报错抄两遍」——
本模块就是为了把这两半分开。

一条 ``Check`` 由四样东西组成
-----------------------------
``label``
    期望是什么，直接进报错文案（``"> 0"`` / ``"非空"`` / ``"(min, max) 二元组"``）。
``run``
    判据本身。**必须是全函数**：任何输入都返回 ``bool``，不许抛 —— 抛了就没法
    区分「这个值不合法」和「这段代码自己坏了」。
``fix``
    不合法时怎么修成一个合法值；``None`` = 修不了。修完必须能通过 ``run``，
    调用方（:meth:`ConfigField.coerce`）对此有断言。
``hint``
    报错文案后面那句「怎么改」，可选。

两种文案模板，不是两种能力
--------------------------
:class:`Check` 报 ``{名} 必须{label}，实际是 {值}``；
:class:`TypeCheck` 报 ``{名} 的类型是 {label}，实际是 {类型}：{值}``。

分开只是因为「类型不对」和「值不对」的读者想看的不是同一句话。写自定义校验器
时继承哪个都行，也可以直接覆写 :meth:`Check.violation` 给出完全自己的文案。

自定义校验器就是这样写的
------------------------
::

    class WavPath(Check):
        \"\"\"路径必须以 .wav 结尾；少写后缀就补上。\"\"\"

        def __init__(self):
            super().__init__(
                label="以 .wav 结尾的路径",
                run=lambda v: isinstance(v, str) and v.lower().endswith(".wav"),
                hint="只支持 wav 格式。",
                fix=lambda v: v if v.lower().endswith(".wav") else v + ".wav",
            )

同一个实例既能挂到声明处的槽位上（``meta_slot(..., check=WavPath())``），
也能写进自定义 Field 的 ``rules()`` 里管运行期的值 —— 它不知道自己站在哪一层。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

__all__ = [
    "Check",
    "IsCallable",
    "IsIntervalShape",
    "IsNonBlank",
    "IsNonEmptySeq",
    "IsNumber",
    "IsOneOf",
    "IsPositive",
    "IsStepShape",
    "IsType",
    "Policy",
    "TypeCheck",
]


class Policy(Enum):
    """不合法时怎么办 —— **每个 Field 一个**，不是每条 ``Check`` 一个。

    按 Field 分派的理由：同一个类的所有槽位对「合理落点」的看法是一致的。
    ``NumberField`` 的越界值该夹；``ChoiceField`` 的不存在选项该回默认；
    ``RangeField`` 的 ``(300, 200)`` 根本没有「合法的那种区间」可言，只能拒收。

    Attributes:
        RAISE: 拒收，抛异常。声明期一律是它。
        REPAIR: 用 ``check.fix`` 修成合法值（夹紧 / 对网格 / 逐分量夹）。
        DEFAULT: 回落到默认值（候选集里没它了，留着没意义）。
    """

    RAISE = "raise"
    REPAIR = "repair"
    DEFAULT = "default"


#: 值不合法的文案模板。
_VALUE_TEMPLATE = "{name} 必须{label}，实际是 {value}。"

#: 类型不合法的文案模板。
_TYPE_TEMPLATE = "{name} 的类型是 {label}，实际是 {kind}：{value}。"


@dataclass(frozen=True)
class Check:
    """一条判据：这个值合不合法 + 不合法怎么修。

    Attributes:
        label: 期望的样子，拼进报错文案。
        run: 判据。**必须全函数**（任何输入都返回 ``bool``，不抛）。
        hint: 「怎么改」那句，跟在后头；空则不拼。
        fix: 修成合法值的函数；``None`` = 修不了，只能拒收。
    """

    label: str
    run: Callable[[Any], bool]
    hint: str = ""
    fix: Callable[[Any], Any] | None = None
    #: 失败时抛哪一类异常。类型判据用 ``TypeError``（和以前一致），其余 ``ValueError``。
    error: type = ValueError

    def passes(self, value: Any) -> bool:
        """``value`` 满足这条判据吗。"""
        return bool(self.run(value))

    def repair(self, value: Any) -> Any:
        """修成合法值。修不了，或者修出来还不合法，都当场抛。

        Raises:
            ValueError: 这条没有 ``fix``。
            AssertionError: ``fix`` 修出来的值自己都过不了 ``run`` —— 那说明
                这个 ``fix`` 写错了，「内存里永远合法」这条就不成立了。
        """
        if self.fix is None:
            raise self.error(f"{self.label} 这条改不了，只能拒绝。")
        fixed = self.fix(value)
        if not self.passes(fixed):
            raise AssertionError(
                f"{self.label} 的 fix 修不出合法值：{fixed!r}。"
                f"这会破坏「内存里那份值永远合法」。"
            )
        return fixed

    def violation(self, name: str, value: Any) -> str:
        """不合法时的报错文案。

        Args:
            name: 谁不合法（槽位名 / 键名 / 类名 —— 由调用方决定）。
            value: 那个不合法的值。

        Returns:
            一句人话。
        """
        text = _VALUE_TEMPLATE.format(
            name=name, label=self.label, value=repr(value),
        )
        return f"{text}{self.hint}" if self.hint else text

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.label!r})"


@dataclass(frozen=True)
class TypeCheck(Check):
    """「类型不对」那一种判据：文案里给的是**实际类型**，不是值。

    单独一个类是因为读者关心的东西不同 —— ``range="0,10"`` 时他想看
    「实际是 str」，而不是把那串字符串再抄一遍。
    """

    def violation(self, name: str, value: Any) -> str:
        text = _TYPE_TEMPLATE.format(
            name=name, label=self.label, kind=type(value).__name__,
            value=repr(value),
        )
        return f"{text}{self.hint}" if self.hint else text


class IsType(TypeCheck):
    """值必须是这几种类型之一（``bool`` 要不要收由调用方显式列出）。"""

    def __init__(self, *types: type, label: str = "", hint: str = "",
                 error: type = ValueError) -> None:
        if not label:
            label = " / ".join(t.__name__ for t in types)
        super().__init__(label=label, run=lambda v: isinstance(v, types),
                         hint=hint, error=error)


class IsOneOf(TypeCheck):
    """值必须是这几个候选之一（枚举型槽位用它，比如 ``PathField.mode``）。"""

    def __init__(self, options, *, article: str = "", hint: str = "",
                 error: type = ValueError) -> None:
        values = tuple(options)
        label = f"{values} {article}".strip()
        super().__init__(label=label, run=lambda v: v in values, hint=hint,
                         error=error)


class IsNonEmptySeq(TypeCheck):
    """值必须是非空序列，且**不是字符串**。

    字符串会被当成字符序列 —— ``options="abc"`` 变成三个选项，那是少写逗号的
    笔误，而它跑起来一切正常，只是下拉框里全是一个个字。
    """

    def __init__(self, *, hint: str = "") -> None:
        super().__init__(
            label="「非空序列」",
            run=lambda v: isinstance(v, (list, tuple)) and len(v) > 0,
            hint=hint or "想给一个选项请写 (值,) —— 带逗号的元组。",
        )


class IsNonBlank(TypeCheck):
    """值必须是非空白字符串。

    空串和全空白在 Qt 那边不会报错，只会让输出恒为空 —— 「能跑但什么都不显示」
    是最难查的一类。
    """

    def __init__(self, *, hint: str = "") -> None:
        super().__init__(
            label="非空白字符串",
            run=lambda v: isinstance(v, str) and bool(v.strip()),
            hint=hint,
        )


class IsCallable(TypeCheck):
    """值必须可调用（``TextField.value_type`` 那种「转成什么」的槽位）。"""

    def __init__(self, *, hint: str = "") -> None:
        super().__init__(label="可调用", run=callable, hint=hint)


class IsNumber(TypeCheck):
    """值是「当数值用的数」—— ``bool`` 不算。

    ``True`` 确实是 ``int`` 的子类，但把 ``True`` 当范围端点 / 步进显然是
    写错了，所以这里单独排除它。
    """

    def __init__(self, *, hint: str = "", error: type = ValueError) -> None:
        super().__init__(
            label="数值（int / float）",
            run=lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
            hint=hint, error=error,
        )


class IsPositive(Check):
    """正数。用来验 ``step`` —— ``<= 0`` 算不出滑块位置。"""

    def __init__(self, *, hint: str = "") -> None:
        super().__init__(
            label="正数",
            run=lambda v: isinstance(v, (int, float))
            and not isinstance(v, bool) and v > 0,
            hint=hint or "位置 = (值 - min) / step，非正数算不出位置。",
        )


class InRange(Check):
    """值落在 ``[lo, hi]`` 内；不合法就夹到最近端点。

    ``fix`` = ``min(max(v, lo), hi)`` —— 这是**唯一**合理的修法，也是
    ``Repair`` 策略能成立的前提。端点是 ``None`` 表示那一侧不设限。
    """

    def __init__(self, lo, hi, *, hint: str = "") -> None:
        self_lo, self_hi = lo, hi
        super().__init__(
            label=f"在 [{lo}, {hi}] 内",
            run=lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
            and (self_lo is None or v >= self_lo)
            and (self_hi is None or v <= self_hi),
            hint=hint,
            fix=lambda v: _clamp(v, self_lo, self_hi),
        )


def _clamp(value, lo, hi):
    """夹到 ``[lo, hi]``；任一端是 ``None`` 就不夹那一侧。"""
    if lo is not None and value < lo:
        value = lo
    if hi is not None and value > hi:
        value = hi
    return value


class IsIntervalShape(TypeCheck):
    """值是 ``(min, max)`` 二元组，且 ``min <= max``。

    文案直接复用 :func:`xiaoe_config_manager.config_field._as_range` 抛出的那套 ——
    声明期和运行期必须是**同一条判据**，否则同一份坏区间在两边会得到两种说法。
    """

    def __init__(self, *, hint: str = "") -> None:
        super().__init__(
            label="(min, max) 二元组",
            run=self._ok,
            hint=hint,
        )

    @staticmethod
    def _ok(value: Any) -> bool:
        from xiaoe_config_manager.config_field_core import _as_range

        try:
            _as_range(value)
        except ValueError:
            return False
        return True

    def violation(self, name: str, value: Any) -> str:
        from xiaoe_config_manager.config_field_core import _as_range

        try:
            _as_range(value)
        except ValueError as exc:
            return str(exc)             # 原样复用：那条文案已经讲清楚了
        return super().violation(name, value)


class IsStepShape(TypeCheck):
    """值是正数步进（数字、``> 0``）。

    同 :class:`IsIntervalShape`：复用 :func:`_check_step` 的文案。
    """

    def __init__(self, *, hint: str = "") -> None:
        super().__init__(label="正数步进", run=self._ok, hint=hint)

    @staticmethod
    def _ok(value: Any) -> bool:
        from xiaoe_config_manager.config_field_core import _check_step

        try:
            _check_step(value)
        except ValueError:
            return False
        return True

    def violation(self, name: str, value: Any) -> str:
        from xiaoe_config_manager.config_field_core import _check_step

        try:
            _check_step(value)
        except ValueError as exc:
            return str(exc)
        return super().violation(name, value)
