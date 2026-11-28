"""声明式配置 —— 键名与默认值写在类里，实例上用点操作。

三样东西，各管一段：

* :class:`ConfigKeysBase` —— 纯声明基类。子类只放「键名 = 默认值」，
  算出 ``DEFAULTS`` 供别处消费（后端、子进程、纯 Python 一侧都读同一份）。
* :class:`ConfigDeclareMixin` —— 在纯声明之上，把每个键做成实例上的 property，
  ``cfg.speed`` 返回 :class:`ConfigItemProxy`。:class:`ConfigBase` 继承本类。
* :class:`ConfigItemProxy` —— 点操作代理。它只认 owner 的
  ``get`` / ``set`` / ``reset`` / ``on`` / ``off``，所以点操作和直接调配置对象
  走的是同一条路（派发、信号、跨线程投递全都一致）。

声明来源只有一处，规则是明确的：

1. 键只认 :class:`ConfigKeysBase` 的子类（以及实现类自己的类体）；
   后端类（``Config`` / ``ConfigMemory`` / 管道）的类字典一律不扫。
2. 默认值必须是 ``str`` / ``int`` / ``float`` / ``bool`` / ``list`` / ``dict`` /
   ``None`` 之一（见 :data:`~xiaoe_config_manager.config_types.DATA_TYPES`）。
   其它东西一律在类创建时 :class:`TypeError` —— 判据是"是不是配置值"，
   不是"猜猜作者想干嘛"。类体里的方法、嵌套类、模块，以及下划线开头的名字，
   属于"本来就不是配置项"，直接跳过，不算违规。
3. 键名不许撞 :data:`RESERVED_KEYS`，也不许撞实现类上已有的任何属性
   （动态判定）—— 命中直接 :class:`TypeError`，不静默。
4. 一条继承链上不准出现同名键（``class Child(AppKeys)`` 里再写一遍 ``app_name``）；
   兄弟基类同名按 Python 的 MRO 走（左边的赢）。

用法::

    from xiaoe_config_manager import Config, ConfigKeysBase, default

    class AppKeys(ConfigKeysBase):
        app_name = default("myapp")
        timeout  = default(30)

    class AppConfig(Config, AppKeys):
        ...

    cfg = AppConfig("config_files/app")
    cfg.app_name.get()        # 'myapp'
    cfg.timeout.set(60)       # 走 AppConfig.set → 落盘 + 派发通知
"""

from __future__ import annotations

import types
from typing import Any, Callable, Generic, TypeVar, overload

from xiaoe_config_manager.config_field import (
    ConfigField,
    meta_key,
    meta_slot_fields,
)
from xiaoe_config_manager.config_types import DATA_TYPES, ConfigValue

__all__ = [
    "RESERVED_KEYS",
    "ConfigFieldView",
    "ConfigKeysBase",
    "ConfigDeclareMixin",
    "ConfigItemProxy",
    "collect_defaults",
    "default",
]

T = TypeVar("T")
T2 = TypeVar("T2")

#: 不许当配置键的名字。
#:
#: 这里只列动态判定看不到的那些 —— 也就是实现类在 ``__init__`` 里赋的实例属性
#: （类字典里没有它们），以及几个语义特殊的名字。方法是动态判定的，不用抄进来。
RESERVED_KEYS = frozenset({
    "DEFAULTS",
    #: 额外属性表，与 ``DEFAULTS`` 同形状（``{键名: ConfigField}``）。
    #: 它不是配置数据、永远不落盘，所以不许被声明成配置键。
    "FIELDS",
    # 声明层 / 代理层自己的
    "item",
    "keys",
    "instance",
    "memory",
    "persist",
    # 后端实现类的实例属性（ConfigBase / Config 的 __init__ 里赋的）
    "config",
    "fname",
    "queues",
    "config_lock",
    "default_config",
    "default_config_callback",
    # 子进程管道自己的实例属性
    "config_set_queue",
    "config_get_queue",
    "child_id",
    # 订阅接口名（manager 侧是方法，桥侧是 Qt 信号）
    "value_changed",
    # get / set / reset 把它当特殊键名：get('all') 读整份、reset('all') 重置整份、
    # set('all', ...) 直接报错。声明它就等于声明一个永远读不到的键（cfg.all.get()
    # 拿到的是整份配置），所以不允许。
    "all",
})


@overload
def default(value: T) -> "ConfigItemProxy[T]": ...


@overload
def default(value: None, type_: type[T2]) -> "ConfigItemProxy[T2 | None]": ...


def default(value: Any = None, type_: Any = None) -> Any:
    """声明一个配置项的默认值。

    运行时就是返回原值 —— 它只为两件事存在：给 IDE 提供类型
    （``default(30)`` 推断成 ``ConfigItemProxy[int]``、``default(None, list)``
    推断成 ``ConfigItemProxy[list | None]``），以及让声明读起来有语义。

    ::

        class AppKeys(ConfigKeysBase):
            timeout = default(30)            # -> ConfigItemProxy[int]
            id_list = default(None, list)    # -> ConfigItemProxy[list | None]

    Args:
        value: 默认值本身（运行时原样返回）。
        type_: 只在 ``value is None`` 时用来给 IDE 标类型，运行时不用。

    Returns:
        传入的 ``value``。
    """
    return value


# ══════════════════════════════════════════════════════════════
# 扫描
# ══════════════════════════════════════════════════════════════

#: 类体里这两个名字不是配置键，扫描时直接跳过。
#:
#: 它们都是「框架自己算出来的表」，与 ``键 = 默认值`` 是并列关系，不是数据。
#: 与 :data:`RESERVED_KEYS` 的区别：在**这里**意味着"扫的时候当没看见"，
#: 在保留字里意味着"作者不许这么写"。两处都要有 —— 少了这里会把它当配置键
#: 扫进去（进而落盘），少了那里则允许作者自己声明一个同名的键。
_NOT_A_KEY = frozenset({"DEFAULTS", "FIELDS"})


def _is_not_a_config_item(value: Any) -> bool:
    """判断类体里某个属性是不是"本来就不是配置项"的东西。

    这一类不需要报错，直接跳过：

    * 方法 / 函数（``def helper(self)``、``staticmethod``、``classmethod``）；
    * 嵌套类（``class Inner``）；
    * 模块（``import os`` 那种）；
    * 描述符（``property`` 已在调用处单独处理）。

    除此之外、又不是 :data:`DATA_TYPES` 的东西，就是作者真的写错了一个默认值，
    该报错（见 :func:`_check_value_type`）。
    """
    return (
        callable(value)
        or isinstance(value, (type, types.ModuleType))
    )


def _check_value_type(cls: type, attr: str, value: Any) -> None:
    """默认值不在 :data:`DATA_TYPES` 里就报错。

    Args:
        cls: 声明所在类（只用来拼报错信息）。
        attr: 属性名。
        value: 被声明的值。

    Raises:
        TypeError: 值的类型不是配置值。
    """
    raise TypeError(
        f"{cls.__name__}.{attr} 不能当配置项的默认值："
        f"它是 {type(value).__name__}，而默认值必须是 "
        f"str / int / float / bool / list / dict / None 之一。"
        f"（不想让它当配置项的话，名字以下划线开头即可。）"
    )


def _declared_in(cls: type) -> dict:
    """扫出 ``cls`` 自己类体里声明的键（不含继承来的）。

    类体里"本来就不是配置项"的东西（方法、嵌套类、模块）跳过；
    其余不是配置值的一律 :class:`TypeError`，不静默忽略。

    带额外属性声明的键（``height = NumberField(...)``）在这里被拆成两部分：
    默认值进返回值，Field 对象进 ``cls._own_fields``。

    Args:
        cls: 要扫描的类。

    Returns:
        ``{键名: 默认值}``。

    Raises:
        TypeError: 某个属性既不是配置值，也不是方法/嵌套类/模块。
    """
    out: dict = {}
    fields: dict = {}
    _scan_into(cls, cls, out, fields)
    cls._own_fields = fields
    return out


def _scan_into(cls: type, base: type, out: dict, fields: dict) -> None:
    """把 ``base`` 类体里声明的键扫进 ``out`` / ``fields``。

    这是**唯一**一处「什么样的类体属性算配置项」的判定，声明扫描和继承
    合并都走它，免得两处规则漂移。

    Args:
        cls: 报错时拼信息用的类（通常是真正在创建的类）。
        base: 真正被扫的类体。
        out: 收集 ``{键名: 默认值}``，就地更新。
        fields: 收集 ``{键名: ConfigField}``，就地更新。
    """
    for attr, value in list(vars(base).items()):
        if attr.startswith("_") or attr in _NOT_A_KEY:
            continue
        if isinstance(value, (property, staticmethod, classmethod)):
            continue
        if _is_not_a_config_item(value):
            continue
        if isinstance(value, ConfigField):
            # Field 代替 default：默认值照收，Field 单独存
            fields[attr] = value
            out[attr] = value.default
            continue
        if not isinstance(value, DATA_TYPES):
            _check_value_type(cls, attr, value)
        out[attr] = value


def _expand_meta_keys(cls: type, out: dict, fields: dict) -> dict:
    """给动态元数据生成扁平配置键，就地写进 ``out`` / ``fields``。

    ``NumberField(range=RangeField(default=(0, 100)))`` 这样的声明会多出一个
    正式配置键 ``<键名>_range_dynamic_meta``（命名见
    :func:`~xiaoe_config_manager.config_field.meta_key`）。它和普通键完全一样：
    进 ``DEFAULTS``、落盘、广播、有 ``reset``、能 ``on()``。

    **递归**：一个槽位指向的 Field 自己也可以有动态槽位（「元数据的元数据」）。
    那种情况下生成键**继续当键名用**，再套一层同样的命名规则::

        NumberField(range=RangeField(default=(0, 100),
                                     title=TextField(default="量程")))
        # ->
        #   gain_range_dynamic_meta                     ← 区间本身
        #   gain_range_dynamic_meta_title_dynamic_meta   ← 区间的标题

    生成的键一律登记进 ``fields`` —— 于是 ``cfg.<生成键>.field`` /
    ``.dyn_meta`` 和普通键一模一样，嵌套那层才取得到。

    Args:
        cls: 正在收集的类（只用来拼报错信息）。
        out: 收集到的 ``{键名: 默认值}``，就地追加。
        fields: 收集到的 ``{键名: ConfigField}``，就地追加生成键。

    Returns:
        ``{生成键名: "宿主键.槽位"}``，已扫过的整条链。

    Raises:
        TypeError: 生成的键名和作者自己声明的某个键同名 —— 静默覆盖等于
            让两个来源抢一个键，必须当场叫停。
    """
    #: 已生成的名字。继承来的 DEFAULTS 里本来就已经带着父类生成的键，
    #: 重扫父类类体时会再生成一次，那不算冲突（同源同名）。
    declared_by_user = _user_declared_names(cls)
    generated: dict[str, str] = {}
    # list()：下面是边扫边往 fields 里加，不能边迭代边改
    for key, field in list(fields.items()):
        _expand_field_meta(cls, key, field, out, fields,
                           declared_by_user, generated, ())
    return generated


def _expand_field_meta(cls: type, key: str, field: "ConfigField",
                       out: dict, fields: dict, declared_by_user: set,
                       generated: dict, seen: tuple) -> None:
    """展开 ``key`` 这个键上的动态槽位，再递归展开子 Field 自己的那些。

    Args:
        cls: 报错信息里用的类。
        key: 这一层 Field 对应的**键名**（顶层是人写的键，深层是生成键）。
        field: 这一层的 Field。
        out: ``{键名: 默认值}``，就地追加。
        fields: ``{键名: ConfigField}``，就地追加生成键。
        declared_by_user: 作者亲手写的键名，用来判撞名。
        generated: 已生成的键，就地追加。
        seen: 这条链上已经见过的 Field ``id()`` —— 防「自己指向自己」那种
            理论上的环（frozen dataclass 其实写不出来，但这条防线不要省）。
    """
    if id(field) in seen:
        return
    seen = seen + (id(field),)
    for slot, sub in meta_slot_fields(field).items():
        name = meta_key(key, slot)
        if name in declared_by_user:
            raise TypeError(
                f"{cls.__name__}: {key}.{slot} 声明成了动态元数据，"
                f"它要自动生成配置键 {name!r}，但你已经在类里声明了这个名字。"
                f"改掉其中一边（给键换个名字，或者别让 {slot} 动态）。"
            )
        generated[name] = f"{key}.{slot}"
        out.setdefault(name, sub.default)
        # 生成的键就是个正经键：登记进 FIELDS，.field / .dyn_meta 才认得它
        fields.setdefault(name, sub)
        _expand_field_meta(cls, name, sub, out, fields,
                           declared_by_user, generated, seen)


def _user_declared_names(cls: type) -> set:
    """``cls`` 及其声明链上，作者**亲手写**的键名（不含自动生成的）。

    用来判断「自动生成的键名有没有撞上作者自己的键」。``_own_declared`` 只装
    类体里写出来的东西，所以它天然不含生成键 —— 拿它当判据不会自我冲突。

    Args:
        cls: 要检查的类。

    Returns:
        键名集合。
    """
    names: set = set()
    for base in cls.__mro__:
        if base is object:
            continue
        names.update(getattr(base, "_own_declared", None) or {})
    return names


def meta_key_map(fields: dict) -> dict:
    """``{自动生成的键名: (宿主键名, 槽位名)}``。

    给需要「这个键是谁生出来的」的地方用 —— 目前只有 ``memory()`` 合成声明类
    时要用：生成的键不能再被当成人写的键塞进合成类，否则重扫一遍会二次生成。

    **递归**靠 :attr:`ConfigKeysBase.FIELDS` 自己就成立了 —— 生成的键也登记在
    那张表里（见 :func:`_expand_meta_keys`），所以「元数据的元数据」会作为
    ``{生成键: (生成键, 槽位)}`` 的一条自然出现，不需要再走一遍树。

    Args:
        fields: ``{键名: ConfigField}``（含生成键）。

    Returns:
        生成键名到 (宿主键, 槽位) 的映射；没有动态元数据就是空 dict。
    """
    out: dict = {}
    for key, field in fields.items():
        for slot in meta_slot_fields(field):
            out[meta_key(key, slot)] = (key, slot)
    return out


def _meta_path(meta_map: dict, name: str) -> list:
    """``name`` 从根到它的那条槽位链：``[(根键, 槽), ..., (父键, 槽)]``。

    沿 :func:`meta_key_map` 一路向上，直到某个键**不是**生成键（人写的）为止。

    Args:
        meta_map: :func:`meta_key_map` 的结果。
        name: 目标生成键名。

    Returns:
        从根到目标的路径；``name`` 不是生成键就是空 list。
    """
    path: list = []
    cur = name
    seen: set = set()
    while cur in meta_map and cur not in seen:
        seen.add(cur)
        owner, slot = meta_map[cur]
        path.append((owner, slot))
        cur = owner
    return list(reversed(path))


def _put_meta_default(field, path: list, value):
    """把 ``value`` 落到 ``field`` 上 ``path`` 指向的那个槽位的 ``default`` 里。

    Args:
        field: 根键的 Field。
        path: :func:`_meta_path` 的结果（根在前）。
        value: 目标槽位的新默认值（会先规整）。

    Returns:
        换成新默认值之后的新 Field（整条链逐层 ``replace``）。
    """
    from dataclasses import replace

    owner_key, slot = path[0]
    sub = getattr(field, slot)
    if len(path) == 1:
        return replace(field, **{slot: replace(sub, default=sub.coerce(value))})
    return replace(field, **{slot: _put_meta_default(sub, path[1:], value)})


def memory_keys_attrs(cls: type, defaults: dict | None = None) -> dict:
    """给 ``memory()`` 合成声明类用的 ``attrs``。

    比原来的实现多两件事，都是动态元数据带来的：

    * **自动生成的键不再进合成的类** —— 它们由宿主的 Field 重新生成一次，
      塞进去等于既声明又不声明；
    * ````defaults`` 里如果给了某个生成键的值**，把它落到宿主 Field 的槽位上
      （``replace(子Field, default=...)``），于是 ``.memory({"volume_range_dynamic_meta": ...})``
      仍然是对的。

    Args:
        cls: 原始声明类（或桥类）。
        defaults: 调用方额外给的默认值。

    Returns:
        ``{键名: 值或 Field}``，直接喂给 ``type("...", (ConfigKeysBase,), attrs)``。
    """
    from dataclasses import replace

    data = {**(getattr(cls, "DEFAULTS", None) or {}), **(defaults or {})}
    fields = getattr(cls, "FIELDS", None) or {}
    meta_map = meta_key_map(fields)
    given = defaults or {}

    attrs: dict = {}
    for key, value in data.items():
        if key in meta_map:
            continue                     # 由宿主 Field 重新生成，这里不写
        field = fields.get(key)
        if field is None:
            attrs[key] = value
            continue
        # 覆盖值先规整再当默认值：``memory({"speed": 999})`` 不该因为
        # 「999 越界」而抛 —— 它的语义是"以这个值起步"，而起步值本来就
        # 会被 :meth:`ConfigField.coerce` 夹到合法区间里。
        attrs[key] = replace(field, default=field.coerce(value))

    # 对生成键的显式覆盖：把新默认值落到**根** Field 的那条槽位链上
    for name in given:
        path = _meta_path(meta_map, name)
        if not path:
            continue                     # 不是生成键，上面已经处理过了
        root = path[0][0]
        if root not in attrs:
            continue
        attrs[root] = _put_meta_default(attrs[root], path, given[name])
    return attrs


def _check_inheritance_conflict(cls: type, own: dict) -> None:
    """拦「一条继承链上出现同名键」。

    只拦 :class:`ConfigKeysBase` 这条线里的重名（``class Child(AppKeys)`` 又写了一遍
    ``app_name``）—— 这正是「到底哪份默认值生效」讲不清的来源。

    兄弟基类同名不拦（保持 Python 的 MRO 行为：左边赢）。

    Args:
        cls: 要检查的类。
        own: :func:`_declared_in` 算出来的「自己类体里声明的键」。

    Raises:
        TypeError: 继承链上出现同名键。
    """
    inherited: dict = {}
    for base in cls.__mro__[1:]:
        if not isinstance(base, type) or not issubclass(base, ConfigKeysBase):
            continue
        for name in getattr(base, "_own_declared", None) or {}:
            inherited.setdefault(name, base)

    dup = sorted(set(own) & set(inherited))
    if not dup:
        return
    detail = "、".join(f"{name}（已在 {inherited[name].__name__} 里声明）" for name in dup)
    raise TypeError(
        f"{cls.__name__} 重复声明了继承链上已有的配置键：{detail}。"
        f"同一个键只能在一处声明 —— 要改默认值请改父类那一行，或者换个键名。"
    )


def _check_reserved(cls: type, keys: dict) -> None:
    """拦「键名砸掉框架自己的属性」：先查显式清单，再动态查实现类。

    动态部分的判据是「这个名字在 MRO 上有没有被赋过值」，但要跳过**纯声明类** ——
    那些类的类体里本来就只有 ``键 = 默认值``，是配置数据的来源，不算"撞"。

    跳过条件必须收窄到「纯声明」：``ConfigDeclareMixin`` 及其子类（``ConfigBase`` /
    ``Config`` / ``ConfigMemory`` / 两个管道类）是**实现类**，它们的类字典里是真正的
    方法和属性，必须查。

    以前这里只判 ``issubclass(base, ConfigKeysBase)``，而实现类全是它的子类，
    于是一路 ``continue`` 过去，``broadcast`` / ``broadcast_all`` / ``flush`` /
    ``path`` / ``update_config`` / ``configupdate_config`` 都能被声明成键。
    后果分三种：``set`` 里 ``self.broadcast(...)`` 抛 ``'ConfigItemProxy' object is
    not callable``、构造期抛 ``expected str, bytes or os.PathLike``、或者
    ``update_config()`` 静默变成读一个代理什么都不做。

    只有 ``get`` / ``set`` / ``reset`` 那一批当时被拦住了 —— 因为它们在 ``ConfigApi``
    上，而 ``ConfigApi`` 不继承 ``ConfigKeysBase``，歪打正着进了检查范围。

    Args:
        cls: 要检查的类。
        keys: 待检查的 ``{键名: 默认值}``。

    Raises:
        TypeError: 命中保留字，或撞上实现类已有的属性名。
    """
    bad = set(keys) & RESERVED_KEYS

    for name in keys:
        if name in bad:
            continue
        for base in cls.__mro__[1:]:
            if base is object:
                continue
            if (
                isinstance(base, type)
                and issubclass(base, ConfigKeysBase)
                and not issubclass(base, ConfigDeclareMixin)
            ):
                continue                     # 纯声明类自己的键，不算撞
            if name in vars(base):
                bad.add(name)
                break

    if bad:
        raise TypeError(
            f"{cls.__name__} 里这些名字不能当配置键（会砸掉配置对象自己的属性，"
            f"或者是 get / set / reset 的特殊键名）：{sorted(bad)}。"
            f"改个名字；没声明的普通键可以走 cfg.item('键名')，特殊键名（如 'all'）不行。"
        )


def collect_defaults(cls: type) -> dict:
    """扫出 ``cls`` 认哪些配置键、默认值各是多少。

    扫描来源（后面的覆盖前面的）：

    1. MRO 上各基类的 ``DEFAULTS``（MRO 正序，所以近的 / 左边的先占位）；
    2. ``cls`` 自己类体里声明的；
    3. MRO 上的纯声明基类（:class:`ConfigKeysBase` 的子类，且不在
       :class:`ConfigDeclareMixin` 那条线上）里声明的。

    实现类（``Config`` / ``ConfigMemory`` / 管道 / Qt 桥）以及 ``object`` 的类字典
    不扫 —— 换句话说，"哪里能写默认值"是明确的。

    Args:
        cls: 要扫描的类。

    Returns:
        ``{键名: 默认值}``；没有声明就是空 dict。

    Raises:
        TypeError: 声明了保留字，或继承链上出现同名键。
    """
    out: dict = {}
    fields: dict = {}

    # ① 继承来的 DEFAULTS / FIELDS
    for base in cls.__mro__[1:]:
        if base is object:
            continue
        for key, value in (base.__dict__.get("DEFAULTS") or {}).items():
            out.setdefault(key, value)
        for key, value in (base.__dict__.get("FIELDS") or {}).items():
            fields.setdefault(key, value)

    # ② + ③ 扫声明来源
    for base in reversed(cls.__mro__):
        if base is object or base is ConfigKeysBase:
            continue
        if base is not cls:
            if not (isinstance(base, type) and issubclass(base, ConfigKeysBase)):
                continue
            if issubclass(base, ConfigDeclareMixin):
                continue                     # 实现类的类字典不扫
        _scan_into(cls, base, out, fields)

    _check_reserved(cls, out)
    # 「每个字段都表态了吗」不再在这里查 —— 那条检查已经搬进
    # ``ConfigField.__init_subclass__``，在 Field 子类**创建时**就拦住，
    # 不用等到它被写进某个声明类才发现。
    # 动态元数据：把每个「写成 Field 的槽位」展开成一个正式配置键。
    # 放在 _check_reserved 之后 —— 那是给作者写的名字查保留字，生成的名字
    # 有自己的撞名判据（见 _expand_meta_keys）。
    _expand_meta_keys(cls, out, fields)
    # 无条件赋值，与 DEFAULTS 同款：作者在类体里写了个 `FIELDS = ...` 的话，
    # 会被这里覆盖掉，而不是留着一个坏值让 proxy.field 在后面炸。
    # 继承来的已经在上面合并进 fields 了，所以清零不会丢东西。
    cls.FIELDS = fields
    return out


# ══════════════════════════════════════════════════════════════
# 声明 / 点操作
# ══════════════════════════════════════════════════════════════

class ConfigKeysBase:
    """纯声明基类：子类只放「键名 = 默认值」，算出 ``DEFAULTS``，不生成点操作。

    "一份声明、多处消费"就靠它 —— 后端、子进程、纯 Python 一侧读的都是
    :attr:`DEFAULTS` 这个普通 dict::

        class AppKeys(ConfigKeysBase):
            app_name = default("myapp")

        AppKeys.DEFAULTS                                # {'app_name': 'myapp'}
        Config(path, default_config=AppKeys.DEFAULTS)   # 非声明式消费
        class AppConfig(Config, AppKeys): ...           # 声明式消费（顺带有点操作）

    规则见模块 docstring。
    """

    #: 本类认得的键与默认值（由 ``__init_subclass__`` 算好）
    DEFAULTS: dict = {}

    #: 本类认得的键的**额外属性**，与 :attr:`DEFAULTS` 同形状
    #: （``{键名: ConfigField}``）。只有用 :mod:`config_field` 里的类声明过
    #: 才会出现；老写法（``default(...)``）不产生这张表。
    #:
    #: 它**不进** ``DEFAULTS``、不落盘、不参与广播 —— 纯元数据。
    FIELDS: dict = {}

    #: 本类自己类体里声明的键（不含继承来的）—— 重名检查要用
    _own_declared: dict = {}

    #: 本类自己类体里声明的额外属性（不含继承来的）—— 继承合并要用
    _own_fields: dict = {}

    def __init_subclass__(cls, **kwargs):
        """子类创建时算出 ``DEFAULTS``（顺带做重名与保留字检查）。

        Args:
            **kwargs: 类关键字参数，原样转给父类。
        """
        super().__init_subclass__(**kwargs)
        own = _declared_in(cls)
        _check_inheritance_conflict(cls, own)
        cls._own_declared = own
        cls.DEFAULTS = collect_defaults(cls)


def _proxy_property(key: str) -> property:
    """把声明键变成类上的 property，实例访问得到 :class:`ConfigItemProxy`。"""
    return property(
        lambda self: self._item(key),
        doc=f"配置项 {key!r} —— .get() / .set(v) / .reset() / .on(cb)",
    )


class ConfigDeclareMixin(ConfigKeysBase):
    """在 :class:`ConfigKeysBase` 之上，把每个声明键做成实例上的点操作属性。

    :class:`ConfigBase` 继承本类，于是 ``Config`` / ``ConfigMemory`` / 管道以及
    用户的 ``AppConfig(Config, AppKeys)`` 全都有点操作。
    """

    def __init_subclass__(cls, **kwargs):
        """子类创建时把声明的键装成实例上的 property。

        Args:
            **kwargs: 类关键字参数，原样转给父类。
        """
        super().__init_subclass__(**kwargs)          # → 先把 DEFAULTS 算好
        for key in cls.DEFAULTS:
            setattr(cls, key, _proxy_property(key))

    def _item(self, key: str) -> "ConfigItemProxy":
        """按 key 取（并缓存）配置项代理。声明键的 property 走这里。

        Args:
            key: 配置键名。

        Returns:
            该键的 :class:`ConfigItemProxy`（同一个键永远返回同一个对象）。
        """
        cache = self.__dict__.setdefault("_config_proxies", {})
        if key not in cache:
            cache[key] = ConfigItemProxy(self, key)
        return cache[key]

    def item(self, key: str) -> "ConfigItemProxy":
        """显式取一个配置项代理：``cfg.item("speed").set(60)``。

        声明的键可以直接 ``cfg.speed``；没声明的键（以及撞了保留字的键）
        走这条。

        Args:
            key: 配置键名。

        Returns:
            该键的 :class:`ConfigItemProxy`。
        """
        return self._item(key)


class ConfigItemProxy(Generic[T]):
    """一个配置项：``cfg.speed.get() / .set(60) / .reset() / .on(cb)``。

    不能手工 new —— 从 ``cfg.键名`` 或 ``cfg.item("键名")`` 拿。

    它只转发给 owner 的 ``get`` / ``set`` / ``reset`` / ``on`` / ``off``，
    所以「点操作」和「直接调配置对象」是同一条路：落盘、广播、派发、Qt 信号
    全都照常。
    """

    __slots__ = ("_owner", "_key", "_field_view", "_dyn_meta")

    def __init__(self, owner: Any, key: str):
        """不要自己 new —— 从 ``cfg.键名`` 或 ``cfg.item("键名")`` 拿。

        Args:
            owner: 配置对象（点操作全部转发给它）。
            key: 配置键名。
        """
        self._owner = owner
        self._key = key
        #: :attr:`dyn_meta` 的懒建缓存
        self._dyn_meta = None

    def get(self) -> T:
        """读这个配置项当前的值。"""
        return self._owner.get(self._key)

    def set(self, value: T) -> None:
        """写这个配置项（落盘 / 广播 / 派发通知都由 owner 负责）。"""
        self._owner.set(self._key, value)

    def reset(self) -> None:
        """把这个配置项恢复成默认值。"""
        self._owner.reset(self._key)

    def on(self, callback: Callable[[T], None]) -> None:
        """监听这个配置项的变化，等价于 ``owner.on(键名, callback)``。

        Args:
            callback: ``(new_value) -> None``。
        """
        self._owner.on(self._key, callback)

    def off(self, callback: Callable[[T], None]) -> None:
        """取消监听（必须是 :meth:`on` 传进去的同一个函数引用）。

        Args:
            callback: 之前注册的那个函数引用。
        """
        self._owner.off(self._key, callback)

    @property
    def key(self) -> str:
        """配置键名（``"speed"`` 这种字符串）。"""
        return self._key

    @property
    def owner(self) -> Any:
        """这个配置项所属的配置对象。

        有了它，一个代理就**自足**了 —— 接受配置项的接口不需要再单独收一个
        ``config=`` 参数::

            def save(item):            # 只要一个句柄
                item.owner.set(item.key, 1)

            save(cfg.speed)
        """
        return self._owner

    @property
    def field(self) -> "ConfigField | ConfigFieldView | None":
        """这个配置项的额外属性，没声明就是 ``None``。

        查的是 owner 的类上那张 :attr:`ConfigKeysBase.FIELDS` 表 ——
        Field 只存在那里一份，代理不复制、也不缓存。

        返回 ``None`` 的两种情况，调用方都要当成"没声明"处理：

        * 这个键是用老写法 ``default(...)`` 声明的；
        * 这是一份非声明式配置（``Config(path, default_config=...)``），
          它的类上根本没有 ``FIELDS``。

        用 ``getattr`` 而不是直接取属性，就是为了第二种情况不抛
        ``AttributeError`` —— 那不是错误，只是没有额外属性而已。

        返回的是 :class:`ConfigFieldView`：它把裸槽位照原样转出来，把**动态
        槽位**换成指向 ``<键名>_<槽名>_dynamic_meta`` 的 :class:`ConfigItemProxy`::

            cfg.volume.field.range         # 裸 tuple，老写法
            cfg.volume.field.range.get()   # 动态：range=RangeField(...)

        为什么要包一层：Field 本身是 frozen 的**类级共享数据**
        （``memory()`` 会 ``replace`` 一份、子进程也在读），它不能持有 owner，
        否则一份声明就绑死到一个实例上。所以"指向哪个键"只能在访问时现算。

        Returns:
            :class:`~xiaoe_config_manager.config_field.ConfigField`
            或 :class:`ConfigFieldView`，或 ``None``。
        """
        template = (getattr(self._owner, "FIELDS", None) or {}).get(self._key)
        if template is None:
            return None
        if not meta_slot_fields(template):
            return template                  # 没有动态元数据：原样给，零开销
        view = getattr(self, "_field_view", None)
        if view is None:
            view = ConfigFieldView(self, self._key, template)
            self._field_view = view
        return view

    @property
    def dyn_meta(self) -> "DynMetaView":
        """**动态元数据**：``cfg.<键>.dyn_meta.<槽位>``，永远是配置项代理。

        这是 :attr:`field` 的「只管动态那一半」版本。两者分工：

        ==========================  ==========================================
        ``cfg.<键>.field``          ``cfg.<键>.dyn_meta``
        ==========================  ==========================================
        静态槽位给**裸值** / 动态槽位给代理    **只有**动态槽位，一律给代理
        没有动态元数据时返回 Field 本体       没有动态元数据时**抛 AttributeError**
        ==========================  ==========================================

        为什么另开一个：``.field`` 的「Field 本体 / 视图 / ``None``」三态是既有
        契约，收窄它等于改所有存量代码的语义。新入口是纯加法。

        值类型是 ``Any`` —— 哪些槽位是动态的只有运行时才知道
        （``meta_slot_fields()`` 现算），静态类型系统看不到这一层；
        但**它是个 :class:`DynMetaView`，所以 ``.get / .set / .reset / .on /
        .off`` 这些方法名是查得到的**。把返回值写成 ``Any`` 会让整条链子下线，
        连方法都不知道有哪些 —— 那是另一回事。

        Returns:
            :class:`DynMetaView`。

        Raises:
            AttributeError: 这个键没有动态元数据（或者干脆没声明 Field）。
                文案会说清楚是哪种情况、以及怎么把它变成动态的。

        Examples:
            ::

                cfg.gain.dyn_meta.range.set([0, 200])
                cfg.gain.dyn_meta.unit.get()
        """
        view = self.field
        if view is None:
            raise AttributeError(
                f"{self._key} 没有声明 Field —— 它没有额外属性，也就没有动态元数据。"
                f"（用 default(...) 声明的键，或者非声明式配置，都会是这种情况。）"
            )
        if not isinstance(view, ConfigFieldView):
            # 没有动态槽位时 .field 直接返回 Field 本体（零开销那条路）
            raise AttributeError(
                f"{self._key} 没有动态元数据：它声明的 "
                f"{type(view).__name__} 里所有槽位都是裸值（固定参数）。"
                f"想让它可运行时改，把某个槽位写成 Field，"
                f"例如 range=RangeField(default=(0, 100))。"
            )
        dyn_meta = self._dyn_meta
        if dyn_meta is None:
            dyn_meta = DynMetaView(view)
            self._dyn_meta = dyn_meta
        return dyn_meta

    def __repr__(self) -> str:
        return f"<ConfigItemProxy {self._key!r}>"


class ConfigFieldView:
    """一个配置项的额外属性**视图**：裸槽位原样给，动态槽位给代理。

    为什么需要它（而不是直接返回 Field）：见 :attr:`ConfigItemProxy.field`。
    一句话 —— Field 是类级共享的 frozen 数据，而"这个槽指向哪个配置键"是
    **实例级**的信息（依赖 owner），两者不能合并成一个对象。

    用法与 Field 完全一样，只是动态槽位多了一次转发::

        view = cfg.volume.field
        view.range          # (0, 100)                —— 老写法，裸值
        view.range.set(...)  # 动态槽位，是真的代理（.get/.set/.on 都在）
        view.title           # 标题

    Args:
        proxy: 宿主配置项代理。
        key: 宿主配置键名。
        template: 声明处那个 Field 实例（frozen，只读）。
    """

    __slots__ = ("_proxy", "_key", "_template", "_slots", "_dyn_meta")

    def __init__(self, proxy: "ConfigItemProxy", key: str,
                 template: ConfigField):
        """不要自己 new —— 从 ``cfg.键名.field`` 拿。

        Args:
            proxy: 宿主配置项代理。
            key: 宿主配置键名。
            template: 声明处那个 Field 实例。
        """
        self._proxy = proxy
        self._key = key
        self._template = template
        # 动态槽位名：只有这些名字的访问要走代理，其余一律透传
        self._slots = frozenset(meta_slot_fields(template))
        #: :attr:`dyn_meta` 的懒建缓存（没有动态槽位时它是 ``None``）
        self._dyn_meta = None

    @property
    def template(self) -> ConfigField:
        """声明处那个 Field 本体（裸走，动态槽位也是 Field 值）。

        给需要"这份声明长什么样"的地方用（例如 ``_field_types`` 类型检查）。
        它**不带** owner —— 别拿它去读动态槽位的当前值。
        """
        return self._template

    @property
    def dyn_meta(self) -> "DynMetaView":
        """**动态元数据**那一半：``cfg.<键>.dyn_meta.<槽位>`` 一律是配置项代理。

        这是读写动态元数据的推荐入口 —— 它只装**写成 Field 的那些槽位**，
        所以拿到的永远是 :class:`ConfigItemProxy`（有 ``.get / .set / .reset /
        .on / .off``），不需要先判断"这个槽是静态还是动态"::

            cfg.gain.dyn_meta.range.set([0, 200])     # 量程
            cfg.device.dyn_meta.options.set([...])    # 候选
            cfg.gain.dyn_meta.unit.get()              # -> "%"

        静态槽位（声明处给的裸值）**不在**这里 —— 它们不是配置项，也改不了。
        访问它们会抛 ``AttributeError`` 并说清楚原因，而不是给一个假的只读对象。

        Returns:
            :class:`DynMetaView`（每次给同一个实例，缓存在宿主代理上）。
        """
        view = self._dyn_meta
        if view is None:
            view = DynMetaView(self)
            self._dyn_meta = view
        return view

    def __getattr__(self, name: str):
        """取槽位：动态的走代理，其余原样返回。

        Args:
            name: 槽位名。

        Returns:
            动态槽位是 :class:`ConfigItemProxy`，其余是 Field 上的裸值。

        Raises:
            AttributeError: 这个名字在 Field 上也不存在。
        """
        if name in self._slots:
            return self._proxy.owner.item(
                meta_key(self._key, name)
            )
        return getattr(self._template, name)

    def __repr__(self) -> str:
        dynamic = sorted(self._slots)
        return (f"<ConfigFieldView {self._key!r}"
                f" template={type(self._template).__name__}"
                f" dynamic={dynamic}>")


class DynMetaView:
    """动态元数据的**专用入口**：``cfg.<键>.dyn_meta.<槽位>``。

    和 :class:`ConfigFieldView` 的区别是「装什么」：

    ==========================  ==========================================
    ``cfg.<键>.field``          ``cfg.<键>.dyn_meta``
    ==========================  ==========================================
    静态槽位给**裸值**（``desc`` → ``"说明"``）   静态槽位不给（``AttributeError``）
    动态槽位给代理                             **只有**动态槽位，一律给代理
    要判断"是不是动态的"                      不用判断，能拿到就是能的
    ==========================  ==========================================

    为什么另开一个而不是把 ``.field`` 改了：``.field`` 的「三态」（Field 本体 /
    视图 / ``None``）是既有契约，动它等于改所有存量代码的语义。新入口是纯加法，
    老代码一个字节不用改。

    类型上每个槽位都是 :class:`ConfigItemProxy`，但**值类型是 ``Any``** ——
    哪些槽位是动态的只有运行时才知道（``meta_slot_fields()`` 现算），静态
    类型系统看不到这一层。方法名、参数名有提示，值类型没有。
    """

    __slots__ = ("_view",)

    def __init__(self, view: "ConfigFieldView"):
        """不要自己 new —— 从 ``cfg.<键>.field.dyn_meta`` 拿。

        Args:
            view: 宿主那个 :class:`ConfigFieldView`。
        """
        self._view = view

    def __getattr__(self, name: str) -> "ConfigItemProxy":
        """取一个**动态**槽位的代理。

        Args:
            name: 槽位名（``"range"`` / ``"options"`` / ``"title"`` ...）。

        Returns:
            该槽位对应的配置项代理。

        Raises:
            AttributeError: 这个槽位在声明处是裸值（不是动态的），或者根本没有
                这个槽位 —— 两种情况报不同的文案。
        """
        view = self._view
        if name in view._slots:
            return view._proxy.owner.item(meta_key(view._key, name))
        names = sorted(view._slots)
        if hasattr(view._template, name):
            raise AttributeError(
                f"{view._key}.{name} 不是动态元数据 —— 声明处给它的是裸值，"
                f"它是个固定参数，没有对应的配置项。"
                f"想让它可运行时改，把声明处的 {name}=值 换成 "
                f"{name}=XxxField(default=值)。"
                f"这个键现在是动态的槽位：{names or '（一个都没有）'}。"
            )
        raise AttributeError(
            f"{view._key} 没有槽位 {name!r}。"
            f"这个键现在是动态的槽位：{names or '（一个都没有）'}。"
        )

    def __dir__(self):
        """补全 / ``dir()`` 只列出真的能取到的动态槽位。"""
        return sorted(self._view._slots)

    def __repr__(self) -> str:
        return (f"<DynMetaView {self._view._key!r}"
                f" dynamic={sorted(self._view._slots)}>")
