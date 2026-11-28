"""配置项的额外属性：声明一个配置项时，顺带说清它的形状。

这个文件是**聚合层**：机制在 :mod:`xiaoe_config_manager.config_field_core`，
具体的 Field 类在 :mod:`xiaoe_config_manager.config_field_classes`。所有公开
名字在这里重新导出，所以 ``from xiaoe_config_manager.config_field import
IntField`` 这类写法一个字符都不用改。

只写默认值说不清「这一项是什么」—— 范围多大、步进多少、有哪些选项、
标题叫什么。这些描述写在这里，绑同一个键的多个控件就不用各抄一份::

    class AppKeys(ConfigKeysBase):
        height = NumberField(
            default=500, range=(0, 1080), step=1, unit="px",
            title="窗口高度", desc="仅对新建窗口生效",
        )

    SliderItem(config_item=cfg.height)      # 标题/范围/步进/单位全从声明来

只管类型，也管值的合法化
------------------------
声明期只做**类型**检查：``range`` 必须是二元组、``options`` 必须是非空序列、
``mode`` 三选一 —— 形状不对当场 ``ValueError``。另有一条：``default`` 必须
落得进 ``range``（并对得到 ``step`` 网格），否则声明自相矛盾。

运行期的值由 :meth:`ConfigField.coerce` 规整：超出 ``range`` 的夹回端点、
不在 ``step`` 网格上的对到最近格、不在候选里的选项归默认。它由 manager 在
**写入 / 重置 / 加载**三条边界上调用，所以内存里、JSON 里、广播给子进程的、
派发给订阅者的**永远是同一个合法值** —— UI 不需要再夹一遍。

**没声明 Field 的键不付任何代价**：走基类的恒等实现，老 ``dict`` 写法的行为
一个字节都不变。

哪些属性放这里
--------------
标准：**配一个纯 CLI（不用 xiaoe_ui）时，这个属性还会不会被用到**。
会用到就留下 —— ``unit``（CLI 打印 ``500 px``）、``start_dir``（选择器起点）、
``check_exists``（CLI 校验路径）都算。

只有画界面才用得上的（``btn_text`` / ``placeholder`` / ``dialog_*`` /
``empty_img_text`` / ``size``）不在这里，由 :mod:`xiaoe_ui.config.field_ui`
以子类扩展。

槽位归属
--------
``title`` / ``desc`` 归 L3（配置行），子类自有字段归 L2（输入控件），
``default`` 是数据本身。三者互不重叠。

为什么 ``kw_only`` + ``frozen``
-------------------------------
``kw_only`` 让漏写参数当场报错，而不是把值塞给隔壁那个参数
（``NumberField(500)`` 会变成 ``range=500``）；同时它对子类加必填槽。

``frozen`` 让一个 Field 实例可以被多处安全共享（同一份声明、``memory()``
合成的类、主题参数），``dataclasses.replace()`` 也能用。
"""

from __future__ import annotations

from xiaoe_config_manager.config_field_core import (
    META_KEY_SEP,
    META_KEY_SUFFIX,
    PATH_MODES,
    ConfigField,
    EncSlot,
    MetaSlot,
    PathMode,
    check_declared_slots,
    check_slot_declaration,
    enc_slot,
    meta_key,
    meta_slot,
    meta_slot_fields,
)
from xiaoe_config_manager.config_field_classes import (
    BoolField,
    ChoiceField,
    ColorField,
    DateField,
    DictField,
    FloatField,
    GradientField,
    ImageField,
    IntField,
    ListField,
    NumberField,
    PathField,
    RangeEndField,
    RangeField,
    TextField,
    range_end,
)
