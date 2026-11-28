"""多进程安全配置管理模块。

标准用法是 ``get`` / ``set`` / ``reset``，老名字
``configget`` / ``configset`` / ``configreset`` 仍然可用（转发到新的三个）。

- :class:`Config` 类：JSON 文件配置
- :class:`ConfigMemory` 类：内存配置（同一个形状：定义类 + 实例化，只是不落盘）
- :class:`ConfigInMainProcessPipe` 类：主进程管道口（结束时调用 ``close()``）
- :class:`ConfigInChildProcessPipe` 类：子进程配置实例（结束时调用 ``close()``）
- :class:`ConfigApi` 类：统一接口（get/set/reset + on/off/value_changed）
- :class:`ConfigBase` 类：行为层（加锁、默认值、订阅、广播、唯一派发点）
- :class:`ConfigKeysBase` 类：声明式配置的纯声明基类
- :class:`ConfigDeclareMixin` 类：把声明键变成点操作属性（Config 系列已继承）
- :class:`ConfigItemProxy` 类：点操作代理（``cfg.键名.get()/.set(v)/.reset()``）
- :func:`default`：声明默认值
- :class:`ConfigField` 以及 :class:`BoolField` / :class:`NumberField` /
  :class:`IntField` / :class:`FloatField` / :class:`ChoiceField` /
  :class:`ColorField` / :class:`TextField` / :class:`PathField` 等：配置项的
  **额外属性**（范围、步进、选项、路径模式、标题、说明……）。它代替
  ``default`` 写在声明处；``cfg.键名.field`` 取得它，没声明就是 ``None``。
  声明期只验形状，**运行期的值由它规整**（``ConfigField.coerce``）：
  超出 ``range`` 的夹回端点、不在 ``step`` 网格上的对到最近格、不在候选里的
  选项归默认 —— 由 manager 在写入 / 重置 / 加载三处调用，所以内存里那份值
  永远合法
- :data:`ConfigValue` / :data:`ConfigDict`：配置值的类型（给注解用）
- :data:`DATA_TYPES`：由 ``ConfigValue`` 推导的运行时元组（给 ``isinstance`` 用）
"""

from .config import Config
from .config_api import ConfigApi
from .config_base import ConfigBase
from .config_dot import (
    ConfigDeclareMixin,
    ConfigFieldView,
    ConfigItemProxy,
    ConfigKeysBase,
    collect_defaults,
    default,
)
from .config_field import (
    META_KEY_SEP,
    META_KEY_SUFFIX,
    PATH_MODES,
    BoolField,
    ChoiceField,
    ColorField,
    ConfigField,
    DateField,
    DictField,
    FloatField,
    GradientField,
    ImageField,
    IntField,
    EncSlot,
    ListField,
    MetaSlot,
    NumberField,
    PathField,
    PathMode,
    RangeEndField,
    RangeField,
    range_end,
    TextField,
    check_declared_slots,
    check_slot_declaration,
    enc_slot,
    meta_key,
    meta_slot,
    meta_slot_fields,
)
from .config_check import (
    Check,
    InRange,
    IsCallable,
    IsIntervalShape,
    IsNonBlank,
    IsNonEmptySeq,
    IsNumber,
    IsOneOf,
    IsPositive,
    IsStepShape,
    IsType,
    Policy,
    TypeCheck,
)
from .config_memory import ConfigMemory
from .config_multiprocess import (
    ConfigInChildProcessPipe,
    ConfigInMainProcessPipe,
)
from .config_types import DATA_TYPES, ConfigDict, ConfigValue

__all__ = [
    "DATA_TYPES",
    "META_KEY_SEP",
    "META_KEY_SUFFIX",
    "PATH_MODES",
    "BoolField",
    "Config",
    "ConfigApi",
    "ConfigBase",
    "ConfigDeclareMixin",
    "ConfigDict",
    "ConfigField",
    "ConfigFieldView",
    "ConfigInChildProcessPipe",
    "ConfigInMainProcessPipe",
    "ConfigItemProxy",
    "ConfigKeysBase",
    "ConfigMemory",
    "ConfigValue",
    "ChoiceField",
    "ColorField",
    "DateField",
    "DictField",
    "FloatField",
    "GradientField",
    "ImageField",
    "IntField",
    "ListField",
    "EncSlot",
    "MetaSlot",
    "enc_slot",
    "NumberField",
    "PathField",
    "PathMode",
    "RangeEndField",
    "RangeField",
    "range_end",
    "TextField",
    "collect_defaults",
    "check_declared_slots",
    "check_slot_declaration",
    "default",
    "meta_key",
    "meta_slot",
    "meta_slot_fields",
    # 校验器（声明期与运行期共用同一套判据）
    "Check",
    "InRange",
    "TypeCheck",
    "Policy",
    "IsType",
    "IsOneOf",
    "IsNumber",
    "IsPositive",
    "IsNonEmptySeq",
    "IsNonBlank",
    "IsCallable",
    "IsIntervalShape",
    "IsStepShape",
]
