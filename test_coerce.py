"""coerce 的正式测试：三条边界 + 各 Field 的规则。

守的是「**内存里那份值永远合法**」这条 —— 它是「UI 不再自己夹」的前提，
也是「滑块位置和右边数字不会各算各的」的根因修法。
"""
import json

import pytest

from xiaoe_config_manager import (
    ChoiceField, ColorField, Config, ConfigKeysBase, ConfigMemory, FloatField,
    IntField, ListField, NumberField, RangeField, TextField,
)


# ══════════════════════════════════════════════════════════════
# 声明期：自相矛盾的 default 当场抛
# ══════════════════════════════════════════════════════════════

def test_default_outside_range_raises():
    """默认值在区间外 → 声明自相矛盾，当场 ValueError。"""
    with pytest.raises(ValueError, match="range"):
        IntField(default=500, range=(0, 100), step=1)


def test_default_off_grid_raises():
    """默认值对不到网格上 → 同样抛（滑块表达不了它）。"""
    with pytest.raises(ValueError, match="网格"):
        IntField(default=7, range=(5, 20), step=3)


def test_default_on_grid_ok():
    """落在网格上的照旧合法。"""
    assert IntField(default=8, range=(5, 20), step=3).default == 8
    assert IntField(default=5, range=(5, 20), step=3).default == 5
    assert IntField(default=20, range=(5, 20), step=3).default == 20


def test_dynamic_range_skips_default_checks():
    """range 是动态的时候判据不成立（此刻只有一个占位区间）。"""
    f = IntField(default=500, range=RangeField(default=(0, 100)), step=1)
    assert f.default == 500


# ══════════════════════════════════════════════════════════════
# 数值：夹紧 + 网格对齐
# ══════════════════════════════════════════════════════════════

def test_int_coerce_clamps():
    f = IntField(default=5, range=(0, 10), step=1)
    assert f.coerce(99) == 10
    assert f.coerce(-99) == 0
    assert f.coerce(5) == 5


def test_int_coerce_snaps_to_grid():
    """网格外**总是**对到最近格（7 → 8，不是「差得不多就算」）。"""
    f = IntField(default=8, range=(5, 20), step=3)
    assert f.coerce(7) == 8
    assert f.coerce(9) == 8
    assert f.coerce(11) == 11


def test_float_coerce_keeps_decimal_places():
    """小数步进按小数位 round，(2.5-0.1)/0.1 那种浮点尾巴不会写出去。"""
    f = FloatField(default=2.5, range=(0.1, 100.0), step=0.1)
    assert f.coerce(2.5) == 2.5
    assert f.coerce(2.55) == 2.5 or f.coerce(2.55) == 2.6
    assert f.coerce(99.9) == 99.9
    assert f.coerce(1000) == 100.0


def test_none_passes_through():
    """``None`` 是「没设」，不是「越界」。"""
    assert IntField(default=None, range=(0, 10), step=1).coerce(None) is None


def test_non_number_raises():
    """往数值键里塞字符串 → TypeError，而且**不写**。"""
    with pytest.raises(TypeError, match="数值"):
        IntField(default=1, range=(0, 10), step=1).coerce("abc")


# ══════════════════════════════════════════════════════════════
# 选项：归默认
# ══════════════════════════════════════════════════════════════

def test_choice_coerce_falls_back_to_default():
    f = ChoiceField(default="a", options=("a", "b"))
    assert f.coerce("a") == "a"
    assert f.coerce("zzz") == "a"


def test_choice_coerce_falls_back_to_first_when_default_gone():
    """默认值本身不在候选里（动态选项下会发生）→ 归第一项。"""
    f = ChoiceField(default="a", options=("b", "c"))
    assert f.coerce("zzz") == "b"


def test_choice_store_index_coerce():
    f = ChoiceField(default=0, options=("a", "b", "c"), store_index=True)
    assert f.coerce(2) == 2
    assert f.coerce(9) == 0
    assert f.coerce("x") == 0


# ══════════════════════════════════════════════════════════════
# 颜色：分量夹到 0~255
# ══════════════════════════════════════════════════════════════

def test_color_coerce_clamps_components():
    f = ColorField(default=[0, 0, 0], rgba=False)
    assert f.coerce([300, -5, 100]) == [255, 0, 100]


def test_color_coerce_fixes_length():
    f = ColorField(default=[0, 0, 0, 255], rgba=True)
    assert f.coerce([1, 2, 3]) == [1, 2, 3, 255]


# ══════════════════════════════════════════════════════════════
# 边界②：写入
# ══════════════════════════════════════════════════════════════

class BasicKeys(ConfigKeysBase):
    v = IntField(default=5, range=(0, 10), step=1, title="值")


class BasicConfig(Config, BasicKeys):
    pass


class BasicMemory(ConfigMemory, BasicKeys):
    pass


def test_set_coerces(tmp_path):
    c = BasicConfig(str(tmp_path / "c"))
    c.set("v", 99)
    assert c.get("v") == 10
    # 落盘的也是规整后的值（flush 才是真正写盘，set 里是延迟落盘）
    c.flush()
    data = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    assert data["v"] == 10


def test_set_raises_keeps_memory_legal(tmp_path):
    """写入抛了就不写 —— 内存保持在调用前的合法状态。"""
    c = BasicConfig(str(tmp_path / "c"))
    with pytest.raises(TypeError):
        c.set("v", "abc")
    assert c.get("v") == 5


def test_dispatch_receives_coerced_value(tmp_path):
    """派发出去的是规整后的值 —— 订阅者看到的和内存里的一致。"""
    c = BasicConfig(str(tmp_path / "c"))
    seen = []
    c.on("v", seen.append)
    c.set("v", 99)
    assert seen == [10]


def test_memory_set_coerces():
    c = BasicMemory()
    c.v.set(99)
    assert c.v.get() == 10


# ══════════════════════════════════════════════════════════════
# 边界③：加载
# ══════════════════════════════════════════════════════════════

def test_load_coerces(tmp_path):
    """磁盘上的越界值在加载时收干净（并落盘）。"""
    p = tmp_path / "c"
    p.with_suffix(".json").write_text('{"v": 150}', encoding="utf-8")
    c = BasicConfig(str(p))
    assert c.get("v") == 10
    data = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    assert data["v"] == 10


def test_memory_init_coerces():
    """内存版构造完也规整一次（它没有磁盘，等价于「加载」）。"""
    c = BasicMemory({"v": 150})
    assert c.get("v") == 10


# ══════════════════════════════════════════════════════════════
# 边界①：重置
# ══════════════════════════════════════════════════════════════

def test_reset_coerces(tmp_path):
    c = BasicConfig(str(tmp_path / "c"))
    c.set("v", 9)
    c.reset("v")
    assert c.get("v") == 5


def test_reset_all_coerces():
    c = BasicMemory()
    c.set("v", 1)
    c.reset("all")
    assert c.get("v") == 5


# ══════════════════════════════════════════════════════════════
# 老写法零成本
# ══════════════════════════════════════════════════════════════

def test_legacy_dict_config_untouched(tmp_path):
    """没声明 Field 的键：一个字节都不变（``set`` 原样进）。"""
    c = Config(str(tmp_path / "c"), default_config={"x": 1})
    c.set("x", 999)
    assert c.get("x") == 999


# ══════════════════════════════════════════════════════════════
# 动态元数据：宿主连带重算
# ══════════════════════════════════════════════════════════════

class DynKeys(ConfigKeysBase):
    vol = IntField(default=50, range=RangeField(default=(0, 100)), step=1,
                   title="音量")
    dev = ChoiceField(default="跟随系统",
                      options=ListField(default=["跟随系统"], item=TextField()),
                      title="设备")


class DynMemory(ConfigMemory, DynKeys):
    pass


def test_meta_change_recomputes_host():
    """range 收紧 → 宿主值被夹；写盘/派发都按新值来。"""
    c = DynMemory()
    c.vol.set(150)
    assert c.vol.get() == 100
    c.vol_range_dynamic_meta.set([0, 50])
    assert c.vol.get() == 50, "元数据一变，宿主就跟着重算"


def test_meta_change_does_not_lose_intent():
    """range **放宽**之后，值停在收紧时的那个（不会自己弹回去）。

    这是「钳制即写盘」的必然结果：收紧那一刻 150 被写成了 50，
    信息已经不在了。要保住它就得在配置之外再存一份「意图」，
    而那正是这套设计刻意不要的东西。
    """
    c = DynMemory()
    c.vol.set(150)                 # → 100
    c.vol_range_dynamic_meta.set([0, 50])       # → 50
    c.vol_range_dynamic_meta.set([0, 200])      # 不会回到 150
    assert c.vol.get() == 50


def test_dynamic_options_recompute_host():
    """候选收窄 → 存的旧选项归默认。"""
    c = DynMemory()
    c.dev_options_dynamic_meta.set(["跟随系统", "扬声器"])
    c.dev.set("扬声器")
    assert c.dev.get() == "扬声器"
    c.dev_options_dynamic_meta.set(["跟随系统"])
    assert c.dev.get() == "跟随系统"


def test_dynamic_options_expand_keeps_value():
    """候选扩大 → 值还在的话不动它。"""
    c = DynMemory()
    c.dev.set("跟随系统")
    c.dev_options_dynamic_meta.set(["跟随系统", "扬声器"])
    assert c.dev.get() == "跟随系统"
