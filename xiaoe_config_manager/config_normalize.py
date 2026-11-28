"""把 ``ConfigField.coerce`` 接到三条边界上 —— 唯一实现点。

**为什么单独一个模块**：``coerce`` 的触发条件（谁是宿主键、哪些槽是动态的、
哪些元数据此刻算「就绪」）和调用时机（set / reset / 加载）如果各写一份，
三个后端必然漂。这里只有一处，三个后端都从这里进。

三条边界
--------
1. **写入**（``set``）：锁内、``_write`` 之前。子进程也是先写自己内存再广播
   （``ConfigInChildProcessPipe._write`` 的顺序），所以钳制必须在 ``_write``
   之前 —— 否则「写进内存的」和「广播出去的」会是两个不同的值。
2. **重置**（``reset``）：``_apply_reset`` 之后。动态 range 收紧后，声明处的
   ``default`` 可能已经越界。
3. **加载**：``Config.__init__`` 读到磁盘值之后。**只认磁盘上真有的元数据** ——
   元数据这次才从 ``DEFAULTS`` 补上的（环境还没就绪，如设备列表要扫描），
   就先不钳制，否则会把用户存的「耳机」永久吃掉（扫描完也救不回）。

收到广播时**不钳制**（``_apply_remote_set`` / ``_replace_all``）：子进程手里的
元数据可能比主进程旧，再钳一次会把主进程刚写的合法值改坏。发起写的那一侧
已经钳过了，且钳制幂等，所以这个取舍是安全的。
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from xiaoe_config_manager.config_field import meta_key, meta_slot_fields

__all__ = [
    "field_of",
    "slot_index",
    "owner_of",
    "meta_of",
    "coerce_key",
    "coerce_all",
    "touch_owner",
]


@lru_cache(maxsize=None)
def slot_index(cls: Any) -> dict:
    """``{键名: [(槽位名, 生成的键名), ...]}`` —— 这个类有哪些动态槽。

    按类缓存：``FIELDS`` 建好之后不会再变。

    **递归**：生成的键自己也可以有动态槽（「元数据的元数据」），所以它既是
    别人的槽位、又是另一张槽位表的宿主 —— 两者都在这张表里。深浅不用管，
    调用方只按「谁是宿主」查。

    Args:
        cls: 配置类。

    Returns:
        键名到「动态槽位表」的映射；没有动态元数据就是空 dict。
    """
    out: dict = {}

    def walk(host: str, field, seen: tuple) -> None:
        if id(field) in seen:
            return
        seen = seen + (id(field),)
        slots = meta_slot_fields(field)
        if not slots:
            return
        out[host] = [(slot, meta_key(host, slot)) for slot in slots]
        for slot, sub in slots.items():
            walk(meta_key(host, slot), sub, seen)

    for key, field in (getattr(cls, "FIELDS", None) or {}).items():
        walk(key, field, ())
    return out


def field_of(cfg: Any, key: str):
    """``cfg`` 那个类上 ``key`` 对应的 Field；没声明就是 ``None``。

    Args:
        cfg: 配置对象。
        key: 键名。

    Returns:
        :class:`~xiaoe_config_manager.config_field.ConfigField` 或 ``None``。
    """
    return (getattr(type(cfg), "FIELDS", None) or {}).get(key)


def owner_of(cfg: Any, meta_key_name: str) -> str | None:
    """``meta_key_name`` 是哪个宿主键生出来的；不是生成键就是 ``None``。

    Args:
        cfg: 配置对象。
        meta_key_name: 可能是生成键的键名。

    Returns:
        宿主键名，或 ``None``。
    """
    for host, slots in slot_index(type(cfg)).items():
        if meta_key_name in {gkey for _, gkey in slots}:
            return host
    return None


def meta_of(cfg: Any, host: str) -> dict:
    """``host`` 的动态槽位**当前值**，``{槽位名: 值}``。

    只收**配置里真的有**的槽位：没落过盘的生成键不进去，于是
    :meth:`ConfigField.coerce` 会退回 ``self`` 上声明的占位值。

    Args:
        cfg: 配置对象。
        host: 宿主键名。

    Returns:
        槽位当前值表（可能为空 dict）。
    """
    return {
        slot: cfg.config[gkey]
        for slot, gkey in slot_index(type(cfg)).get(host, ())
        if gkey in cfg.config
    }


def coerce_key(cfg: Any, key: str, value: Any) -> Any:
    """写入前把一个值规整好。

    对**元数据键**（``<宿主>_<槽名>_dynamic_meta``）只规整它自己 —— 宿主键的重算必须在
    它写进配置**之后**做（见 :func:`touch_owner`），顺序反了会用旧元数据算。

    Args:
        cfg: 配置对象。
        key: 键名。
        value: 要写入的值。

    Returns:
        规整后的值。没声明 Field 的键原样返回。
    """
    field = field_of(cfg, key)
    if field is None:
        return value
    return field.coerce(value, meta_of(cfg, key))


def coerce_all(cfg: Any) -> bool:
    """把整份配置里的**所有非生成键**规整一遍。

    只处理宿主键（以及非元数据的普通声明键），不处理生成出来的元数据键本身
    —— 元数据是输入，它的宿主才是要重算的那个。生成键现在也登记在 ``FIELDS``
    里（嵌套那层要靠它），所以这里必须显式跳过它们，否则就会去「规整元数据」。

    Args:
        cfg: 配置对象。

    Returns:
        ``True`` 表示至少有一个键的值变了。
    """
    generated = {
        gkey for slots in slot_index(type(cfg)).values() for _, gkey in slots
    }
    changed = False
    for key, field in (getattr(type(cfg), "FIELDS", None) or {}).items():
        if key not in cfg.config or key in generated:
            continue
        new = field.coerce(cfg.config[key], meta_of(cfg, key))
        if new != cfg.config[key]:
            cfg.config[key] = new
            changed = True
    return changed


def touch_owner(cfg: Any, written_key: str) -> bool:
    """元数据键写进去之后，把它的宿主键（以及宿主的宿主）重算一遍。

    这是「环境就绪」的那一刻：设备列表扫描完 ``set`` 进来的那一下，存着的
    旧设备名才获得判断依据 —— 还在列表里就留着，不在就归默认。

    **沿链向上**：``a_range_dynamic_meta_title_dynamic_meta`` 变了要重算
    ``a_range_dynamic_meta``，它又变了要再重算 ``a``。一层写完就收工的话，
    最顶上那个真正被界面读的值会停在旧元数据算出来的结果上。

    Args:
        cfg: 配置对象。
        written_key: 刚写进去的键（不是生成键就什么都不做）。

    Returns:
        ``True`` 表示链上至少有一个键的值因此变了。
    """
    changed = False
    seen: set = set()
    key = written_key
    while True:
        host = owner_of(cfg, key)
        if host is None or host in seen or host not in cfg.config:
            return changed
        seen.add(host)
        field = field_of(cfg, host)
        if field is None:
            return changed
        new = field.coerce(cfg.config[host], meta_of(cfg, host))
        if new != cfg.config[host]:
            cfg.config[host] = new
            changed = True
        key = host
