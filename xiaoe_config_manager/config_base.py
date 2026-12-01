"""配置对象的行为层 —— 加锁、默认值、订阅、广播，以及唯一派发点。

文件版（:class:`~xiaoe_config_manager.config.Config`）、内存版
（:class:`~xiaoe_config_manager.config_memory.ConfigMemory`）、子进程管道
（``ConfigInChildProcessPipe``）都继承 :class:`ConfigBase`，只实现几个存储原语：

    _read        读单个键（缺键必须抛 KeyError）
    _read_all    读整份
    _write       写一个键（只改存储，调用方已持锁）
    _apply_reset 按键回默认值（调用方已持锁）
    _save        持久化（内存版是空实现；调用方已持锁）

其余全在这一层，所以"每次写完都要派发一次"这条纪律只有一处实现：

    set(key, value)  → 加锁 → _write() → _save() → 广播 → 解锁 → _dispatch()
    reset(key)       → 加锁 → 重算默认值 → _apply_reset() → _save() → 广播 → 读回 → 解锁 → _dispatch()

:meth:`ConfigBase._dispatch` 是**唯一的派发点** —— 谁要接管通知（比如 Qt 桥），
重写它就行，不要另外找地方发通知。
"""

from __future__ import annotations

import copy
import sys
import threading
import traceback
from typing import Callable, Literal, overload

from xiaoe_config_manager.config_api import ConfigApi
from xiaoe_config_manager.config_dot import ConfigDeclareMixin, ConfigKeysBase
from xiaoe_config_manager.config_normalize import (
    coerce_all, coerce_key, owner_of, touch_owner,
)
from xiaoe_config_manager.config_pipe_protocol import GETALL, ORIGIN, RESET, SET
from xiaoe_config_manager.config_types import ConfigDict, ConfigValue

__all__ = ["ConfigBase"]


class ConfigBase(ConfigDeclareMixin, ConfigApi):
    """配置对象的行为层。

    模板方法把「改值」和「通知」钉在一起::

        set(key, value)  → 加锁 → 子类的 _write() → 落盘/广播 → 解锁 → _dispatch()
        reset(key)       → 加锁 → 重算默认值 → 子类的 _apply_reset() → 落盘/广播 → 读回 → 解锁 → _dispatch()

    ``_dispatch`` 是唯一的派发点 —— 谁要接管通知（比如 Qt 桥），重写它就行，
    不要另外找地方发通知。

    线程语义：``set`` / ``reset`` 返回时值已经生效，与监听器跑没跑完无关。
    """

    def __init__(
            self,
            default_config: dict | None = None,
            default_config_callback: Callable | None = None,
    ):
        """行为层初始化（子类的 ``__init__`` 记得调它）。

        这里**不挑**默认值表 —— 只把调用方给的东西存下来，挑由子类在读完数据之后
        调 :meth:`_resolve_default_config` 做（文件版要先读盘，回调也要看到那份）。

        Args:
            default_config: 调用方给的静态默认值（给了就是整份，见
                :meth:`_resolve_default_config`）。
            default_config_callback: 动态默认值回调，参数是当前配置；
                ``reset`` 时总会调用它。
        """
        #: 向子进程广播用的队列注册表：``[(set_queue, get_queue), ...]``
        self.queues: list = []
        #: 保护配置数据与队列表的可重入锁。
        #:
        #: 用 ``RLock`` 而不是 ``Lock``：锁内会调 ``update_config``、``_read_all_locked``
        #: 和用户的默认值回调，这些路径都可能再进一次同一条锁（回调里 set、
        #: 子类原语里读整份）。``Lock`` 遇到这种重入就是死锁。
        #:
        #: free-threading 构建（``Py_GIL_DISABLED=1``）下也用它：那时没有 GIL 帮忙
        #: 串行化，凡是"迭代 + 可能被别的线程改"的地方都必须显式持锁。
        self.config_lock = threading.RLock()
        #: 默认值（reset 的目标）。深拷贝：类声明 / 调用方传进来的对象不与本实例共享。
        #:
        #: 构造时这里是"调用方给的那份"，还没经过 :meth:`_resolve_default_config` 挑选；
        #: 子类读完数据之后会把它换成最终的那一份。
        self.default_config: dict = copy.deepcopy(default_config or {})
        #: 调用方显式传了 ``default_config`` 吗 —— 决定层叠规则取哪一层。
        #: 不能用 ``default_config is not None`` 现推：空 dict ``{}`` 也算"传了"，
        #: 而且子类读完盘之后手里只剩 ``self.default_config`` 了。
        self._default_config_given: bool = default_config is not None
        #: 动态默认值回调（优先于上面的静态默认值）
        self.default_config_callback: Callable | None = default_config_callback
        #: 当前值
        self.config: dict = {}

        self._listeners: dict[str, list[Callable]] = {}
        self._value_listeners: list[Callable] = []
        #: 保护上面两个订阅列表。独立于 ``config_lock``：派发不该被落盘/广播挡住，
        #: 订阅变更也不该等一次磁盘写。
        #:
        #: free-threading 下 list 的 append/remove 与迭代并发是真实的数据竞争
        #: （``tuple()`` 快照只保证"当轮不被改"，取快照那一刻仍可能和 append 撞上）。
        self._subscribers_lock = threading.Lock()

        #: 当前线程正在执行的那次 ``set`` / ``reset`` 由谁发起。
        #:
        #: 单进程 / 主进程自己发起的写，origin 恒为 ``None``；只有子进程经管道发来的
        #: 写才有 ID。`ConfigInMainProcessPipe` 在收消息的线程里把它设成本子进程的 ID，
        #: ``broadcast`` 再把它挂到广播消息上带回去 —— 子进程据此认出"这是我自己的回声"。
        #:
        #: 用 ``threading.local`` 是因为同一个配置对象可能被多个线程同时写，标记必须
        #: 跟着线程走，不能挂在实例上（否则一个子进程的写会让另一个子进程的回声被误认）。
        self._origin = threading.local()

    def _current_origin(self) -> str | None:
        """当前线程正在发起的变更的 origin（没有就是 ``None``）。

        子进程管道覆写它，恒返回自己的 ID —— 它发出的每一条写都是"自己"发起的。
        基类读线程局部变量，供 `ConfigInMainProcessPipe` 在收消息时设置。
        """
        return getattr(self._origin, "value", None)

    # ══════════════════════════════════════════════════════════
    # 默认值：层叠规则
    # ══════════════════════════════════════════════════════════

    def _resolve_default_config(self, init_use_callback: bool = True) -> dict:
        """挑出这一刻生效的那份默认值（``reset`` 的目标），并装回本实例。

        这是三个后端**唯一**的默认值来源，规则也只有一条 —— **最高可用层独占**：

        ==============================  ==================================
        调用方给了什么                    用哪份
        ==============================  ==================================
        回调 + ``init_use_callback=True``  回调的返回值
        ``default_config``（含空 dict）    传进来那份
        都没有                            类声明的 ``DEFAULTS``
        ==============================  ==================================

        这是**独占**，不是叠加：选了回调就不再并 ``default_config``，选了
        ``default_config`` 就不再并 ``DEFAULTS``。**想要合并请自己合**
        （``{**Keys.DEFAULTS, **你的}``），别指望这里有隐藏的层叠。

        三个后端的差别只有"什么时候调"：文件版读完盘之后调（回调要看到磁盘上
        的真实配置），内存版构造时调，子进程那版不调（它的默认值由主进程广播
        下来，见 ``ConfigInChildProcessPipe``）。

        Args:
            init_use_callback: 这次是否允许用回调。``False`` 时这一层直接跳过，
            退到下一层去（供 ``Config(init_use_callback=False)`` 使用）。

        Returns:
            选中的那份默认值（深拷贝，与本实例、与类声明都不共享）。
        """
        if self.default_config_callback and init_use_callback:
            chosen = self.default_config_callback(self.config)
        elif self._default_config_given:
            chosen = self.default_config
        else:
            # 深拷贝：类声明里的 list / dict 不能被实例共享，否则一个实例的
            # 改动会串到同类其它实例（甚至改掉类属性本身）
            chosen = type(self).DEFAULTS or {}
        self.default_config = copy.deepcopy(chosen)
        return self.default_config

    # ══════════════════════════════════════════════════════════
    # 存储原语（子类实现）
    # ══════════════════════════════════════════════════════════

    def _read(self, key: str) -> ConfigValue:
        """读单个键（子类实现）。

        Args:
            key: 配置键名。

        Raises:
            KeyError: 键不存在 —— 缺键必须报错，不要静默返回 None。
        """
        raise NotImplementedError

    def _read_all(self) -> ConfigDict:
        """读整份配置（子类实现）。"""
        raise NotImplementedError

    def _read_all_locked(self) -> ConfigDict:
        """读整份配置调用方已持 config_lock。与锁无关则直接路由_read_all。"""
        return self._read_all()

    def _write(self, key: str, value: ConfigValue) -> None:
        """写一个键（子类实现）。只改存储，不负责派发；调用方已持锁。

        Args:
            key: 配置键名。
            value: 配置值。
        """
        raise NotImplementedError

    def _apply_reset(self, key: str) -> None:
        """把一个键（或 ``'all'``）改回 ``self.default_config``（子类实现）。

        Args:
            key: 配置键名，或 ``'all'``。调用方已持锁。
        """
        raise NotImplementedError

    def _save(self) -> None:
        """延迟持久化（子类实现）。内存版是空实现；调用方已持锁。"""
        raise NotImplementedError

    def _flush_locked(self) -> None:
        """持久化（子类实现）。内存版是空实现；调用方已持锁。"""
        raise NotImplementedError

    # ══════════════════════════════════════════════════════════
    # 标准三件套
    # ══════════════════════════════════════════════════════════

    @overload
    def get(self, key: Literal["all"]) -> ConfigDict: ...

    @overload
    def get(self, key: str) -> ConfigValue: ...

    def get(self, key: str) -> ConfigValue | ConfigDict:
        """读配置。

        返回值是**深拷贝**：改它（哪怕改里面的嵌套 list / dict）不会动到配置里那份。

        传字面量 ``"all"`` 时静态类型是整份 ``dict``（见 :class:`ConfigApi` 的说明），
        于是 ``cfg.get("all")["键"]`` 能直接过类型检查。

        Args:
            key: 配置键；``'all'`` 时返回整份配置。

        Raises:
            KeyError: 键不存在。
        """
        if key == "all":
            return self._read_all()
        return self._read(key)

    def set(self, key: str, value: ConfigValue) -> None:
        """写配置 → 落盘/广播 → 派发一次通知。

        存进去的是 ``value`` 的**深拷贝**：调用方之后改自己那个对象，配置不受影响。

        **值会先被规整**（声明了 Field 的键）：超出 ``range`` 的夹回端点、
        不在 ``step`` 网格上的对到最近格、不在候选里的选项归默认。规整**只做
        一次、在这一层做**，所以内存里、JSON 里、广播给子进程的、派发给订阅者
        的**永远是同一个合法值** —— UI 不需要再夹一遍，滑块位置和右边数字
        也就不会各算各的。

        「用了 Field 才规整」是字面意思：没声明 Field 的键（老 ``dict`` 写法）
        走 :meth:`ConfigField.coerce` 的恒等实现，一个字节都不变。

        Args:
            key: 配置键名。``'all'`` 是保留键名（只给 ``get('all')`` / ``reset('all')``
                用），写它没有任何意义，所以这里直接报错。
            value: 配置值。

        Raises:
            TypeError: ``key == 'all'`` —— 它是"整份配置"的特殊键名，不指向任何一个
                配置项。要一次改多个键就逐个 ``set``。或者值的**类型**根本不是
                这个 Field 收的那种（往数值键里塞字符串）。抛了就**不写**，
                内存保持在调用前的合法状态。
        """
        if key == "all":
            raise TypeError(
                "'all' 是保留键名：get('all') 读整份配置、reset('all') 重置整份，"
                "它不对应任何单个配置项，不能用来写。要改多个键请逐个 set(key, value)。"
            )
        host = None
        host_before = None
        with self.config_lock:
            # 规整在锁内做：要读「当前动态元数据」来判断，而元数据本身也是
            # 配置键，会被别的线程改。
            value = coerce_key(self, key, value)
            self._write(key, value)
            # 元数据键写完之后，它的宿主键按**新**元数据重算一次。顺序不能反 ——
            # 重算必须发生在元数据已经进配置之后。
            host = owner_of(self, key)
            if host is not None and host in self.config:
                host_before = self.config[host]
                touch_owner(self, key)
            self._save()
            self.broadcast(key, value)
            if host is not None and host in self.config:
                self.broadcast(host, self._read(host), reset=True)
        self._dispatch(key, value)
        if host is not None and host in self.config and \
                self.config[host] != host_before:
            # 宿主被元数据变化连带改了 —— 这是一次真实的变更，要通知
            self._dispatch(host, self._read(host))

    def reset(self, key: str) -> None:
        """把配置恢复成默认值 → 落盘/广播 → 派发通知。

        Args:
            key: 配置键名，或 ``'all'``（重置全部）。

        **派发规则**：动了的键就通知，**不看值变没变**。

        * ``reset('某个键')`` → 一条 ``(key, 新值)``；
        * ``reset('all')`` → **每个键各一条** ``(该键, 新值)``，再补一条
          ``('all', 整份 dict)``。

        整份重置为什么要逐键发：订阅者通常只关心自己那个键（``cfg.on(键, cb)``
        或 ``value_changed`` 里判键），只发一条 ``'all'`` 的话它们全都收不到。
        逐键那 N 条**不做差异比较** —— 即使某个键重置后还是原值也照发，和
        :meth:`set` 的取向一致（``set`` 一个相同的值同样派发）。

        收尾那条 ``'all'`` 不是"变化通知"，而是唯一能表达**键集合动了**的东西：
        某个键在重置后被删掉时不在新配置里，逐键发不出值，只有整份里能看出来。

        子进程管道（``ConfigInChildProcessPipe``）的 reset 是异步的：它只发消息，
        本地缓存要等主进程把新值带回来才变。那条路径**跳过**这里的当场派发
        （:meth:`_dispatch_on_reset` 返回 ``False``），改由收到广播时按同样的
        规则派发，且派发的是真正的新值 —— 不会出现"先收到旧值、再收到新值"两发。
        """
        with self.config_lock:
            if self.default_config_callback:
                # 回调返回的 dict 由本实例接管，深拷贝一份存着
                self.default_config = copy.deepcopy(self.default_config_callback(
                    None if key == "all" else self.config
                ))
            self._apply_reset(key)
            # 重置也要规整：动态 range 收紧之后，声明处的 default 可能已经越界。
            coerce_all(self)
            self._flush_locked()
            if key == "all":
                self.broadcast_all()
                new_value = self._read_all_locked()
            else:
                self.broadcast(key, self._read(key), reset=True)
                new_value = self._read(key)
            dispatch_now = self._dispatch_on_reset()
        if not dispatch_now:
            return

        if key == "all":
            for k, v in new_value.items():
                self._dispatch(k, v)
            self._dispatch("all", new_value)
        else:
            self._dispatch(key, new_value)

    def _dispatch_on_reset(self) -> bool:
        """``reset`` 是否要在返回前当场派发一次。

        基类返回 ``True``：文件版 / 内存版在这一步已经把值改成新默认值了，
        当场派发出去的就是正确的新值。

        子进程管道覆写成 ``False``：它只发了消息，此刻读到的还是旧值。派发旧值
        没有意义，还会让监听器收到"旧值→新值"两次通知。真正的新值在广播回来时
        派发一次（见 ``ConfigInChildProcessPipe._handle_remote``）。
        """
        return True

    def broadcast(self, key: str, value: ConfigValue, reset: bool = False) -> None:
        """把一个键的变更发给所有子进程（没有队列就是空操作）。

        消息带上 ``origin``：这次变更是谁发起的。主进程自己写的填 ``None``，
        从某个子进程转发来的填它的 ID —— 那个子进程收到广播后发现 origin 是
        自己，就知道这是回声、不用再派发一次。

        发出去的是 ``value`` 的**深拷贝**，不是调用方那个对象：``Queue.put``
        立即返回，真正 pickle 发生在队列的 feeder 线程里。调用方 ``set`` 返回后
        立刻改自己那个 list / dict（很常见），feeder 线程就会序列化到改过的内容，
        子进程拿到的值比主进程内存和文件都新 —— 那是数据不一致，不是"最新值"。

        没有队列时在深拷贝之前就返回，所以纯单进程用法为这条不付任何代价。

        Args:
            key: 变了的键。
            value: 新值。
            reset: 这是 ``reset`` 触发的，子进程要做悲观重置而不是乐观写。
        """
        with self.config_lock:
            queues = tuple(self.queues)
            origin = self._current_origin()
        if not queues:
            return
        msg = {
            'call': RESET if reset else SET,
            'args': [key, copy.deepcopy(value)],
            ORIGIN: origin,
        }
        for _, get_queue in queues:
            get_queue.put(msg)

    def broadcast_all(self) -> None:
        """把整份配置发给所有子进程（``reset('all')`` 与初始同步用）。

        发出去的是**某一时刻的快照**，不是 ``self.config`` 这个还会变的对象：
        ``multiprocessing.Queue.put`` 立即返回，真正 pickle 发生在它自己的
        feeder 线程里 —— 那时本方法早已返回、锁也放了，别的线程正在 ``set``。
        传活对象等于让 feeder 线程去读一个边写边读的 dict。

        为什么不用 ``copy.deepcopy`` 造快照：``set`` / ``reset`` 改数据时是
        **换引用**（copy-on-write，见各后端的 ``_write`` / ``_apply_reset``），
        所以 ``self.config`` 指向的那个 dict 一旦被发布就再也不会被改 ——
        直接传引用就是一份天然的快照，连拷贝都省了。

        整份替换一样要带 ``origin``：``reset('all')`` 可能是子进程发起的，
        那个子进程收到整份后不该再把自己的重置通知一遍。
        """
        with self.config_lock:
            if not self.queues:
                return
            snapshot = self.config          # 换引用语义下，这个对象不会再被改
            queues = tuple(self.queues)
            origin = self._current_origin()
        for _, get_queue in queues:
            get_queue.put({'call': GETALL, 'args': [snapshot], ORIGIN: origin})

    def update_config(self):
        """把整份配置推给所有子进程队列。``broadcast_all`` 的旧名字。

        留着是因为它已经在 xiaoe_ui 之类的调用方里出现过；新代码用
        :meth:`broadcast_all`，那个名字说明了它发的是"整份"。
        """
        self.broadcast_all()

    def configupdate_config(self, key: str, last_value: ConfigValue = None):
        """更新默认值：用户值还停在旧默认值上时，跟着换成新默认值。

        Args:
            key: 要更新的配置项。
            last_value: 旧的默认值。

        Raises:
            KeyError: 配置里没有 ``<key>_reseted`` 标记 —— 这是硬前提，
                缺了就是没按规矩预置（见 README）。
        """
        if not self.get(f"{key}_reseted"):
            if last_value is None or self.get(key) == last_value:
                self.reset(key)
            self.set(f"{key}_reseted", True)

    # ══════════════════════════════════════════════════════════
    # 订阅 + 派发
    # ══════════════════════════════════════════════════════════

    def on(self, key: str, callback: Callable[[ConfigValue], None]) -> None:
        """订阅单个键的变化，``callback(value)``。

        回调是普通 Python 引用：不随接收者销毁自动断开。长生命周期配置上注册的
        短命对象要自己 :meth:`off`，或者改用 :meth:`value_changed`。

        Args:
            key: 配置键名。
            callback: ``(new_value) -> None``。
        """
        with self._subscribers_lock:
            self._listeners.setdefault(key, []).append(callback)

    def off(self, key: str, callback: Callable[[ConfigValue], None]) -> None:
        """取消 :meth:`on` 注册的回调（必须是同一个函数引用）。

        Args:
            key: 配置键名。
            callback: 之前注册的函数引用。

        Raises:
            ValueError: 键在、但回调不在它的列表里。键本身没出现过则静默返回
                （这一条是历史行为，改它会砸掉调用方的收尾逻辑）。
        """
        with self._subscribers_lock:
            if key in self._listeners:
                self._listeners[key].remove(callback)

    def value_changed(self, callback: Callable[[str, ConfigValue], None]) -> None:
        """订阅所有键的变化，``callback(key, value)``。

        Args:
            callback: ``(key, new_value) -> None``。

        桥（``xiaoe_ui``）把同一个名字实现成 Qt 信号：那边是
        ``cfg.value_changed.connect(slot)``，这边是方法调用；取消订阅这边用
        :meth:`off_value_changed`，桥侧用 ``.disconnect(slot)``。
        """
        with self._subscribers_lock:
            self._value_listeners.append(callback)

    def off_value_changed(self, callback: Callable[[str, ConfigValue], None]) -> None:
        """取消 :meth:`value_changed` 注册的回调（必须是同一个函数引用）。

        Args:
            callback: 之前注册的函数引用。

        Raises:
            ValueError: 回调不在订阅列表里（与 :meth:`off` 的取向一致：
                注销一个没注册过的回调属非预期行为，不静默吞掉）。
        """
        with self._subscribers_lock:
            self._value_listeners.remove(callback)

    @classmethod
    def memory(cls, defaults: dict | None = None) -> "ConfigBase":
        """便捷路径：不写类，直接照当前类造一份内存版（``Config.memory({...})``）。

        **标准做法是定义类**（和文件版一样）::

            class AppMemory(ConfigMemory, AppKeys): ...
            mem = AppMemory()

        这条便捷路径存在的意义：临时配置、老代码兼容、以及 ``AppConfig.memory()``
        这种"照本类的声明再造一份内存版"的用法 —— 它内部就是按 ``cls.DEFAULTS``
        合成一个临时声明类，所以点操作、订阅、``get('all')`` 一样都不少。

        声明了额外属性（``FIELDS``）的类也照搬：合成类里放的是**带新默认值的
        Field 副本**，所以 ``AppCfg.memory({"height": 999})`` 之后
        ``cfg.height.field`` 仍然拿得到范围/步进，只是 ``default`` 变成 999。

        Args:
            defaults: 额外默认值，盖在同名声明值上面 —— 最终默认值是
                ``{**cls.DEFAULTS, **defaults}``，同时也是 reset 的目标。

        Returns:
            :class:`~xiaoe_config_manager.config_memory.ConfigMemory` 实例
            （有声明键时是它的一个子类，好把点操作也带上）。
        """
        from xiaoe_config_manager.config_memory import ConfigMemory

        data = {**(getattr(cls, "DEFAULTS", None) or {}), **(defaults or {})}
        if not getattr(cls, "DEFAULTS", None):
            # 没有声明键 → 不用合成类，直接给内存后端
            return ConfigMemory(data)

        # 有声明键：把键合成一个临时声明类挂上去，这样 cfg.键名 的点操作也在。
        # 声明了额外属性的键，那个位置放 Field 而不是裸值 —— 扫描器会把
        # default 摘出来放进 DEFAULTS、把 Field 收进 FIELDS，两边都对。
        # 动态元数据生成的键交给 memory_keys_attrs 处理（它知道哪些是生成出来的）。
        from xiaoe_config_manager.config_dot import memory_keys_attrs

        attrs = memory_keys_attrs(cls, defaults)
        keys_cls = type(f"_{cls.__name__}MemoryKeys", (ConfigKeysBase,), attrs)
        memory_cls = type(f"{cls.__name__}Memory", (ConfigMemory, keys_cls), {})
        return memory_cls(data)

    def _dispatch(self, key: str, value: ConfigValue) -> None:
        """唯一派发点：把一次变更发给所有订阅者。

        Args:
            key: 变了的配置键。
            value: 新值（事件发生那一刻的快照）。

        三条纪律：

        * 遍历的是快照 —— 回调里再注册的监听器不会在当轮被调用（与 Qt 信号一致）；
        * **逐个隔离**：某个回调抛异常只打一份堆栈（见
          :meth:`_report_listener_error`），其余回调照常跑，也不会冒给
          ``set`` / ``reset`` 的调用方 —— 一个订阅出问题不该把整轮通知带走。
        * **回调里再写，算主进程自己发起的**：调用回调期间把 origin 临时清成
          ``None``。回调是用户代码，它在里面 ``set`` 另一个键，那次广播的发起者
          是"主进程"而不是"刚刚那条消息的子进程"；不清的话 origin 还是管道线程
          设的那个 ID，子进程收到后会当成自己的回声丢掉 —— 表现是值写进去了、
          界面不更新。
        """
        origin = self._current_origin()
        if origin is not None:
            self._origin.value = None            # 回调属主进程自己的行为
        try:
            for callback in tuple(self._listeners.get(key, ())):
                try:
                    callback(value)
                except Exception:                # noqa: BLE001
                    self._report_listener_error(key, callback)
            for callback in tuple(self._value_listeners):
                try:
                    callback(key, value)
                except Exception:                # noqa: BLE001
                    self._report_listener_error(key, callback)
        finally:
            if origin is not None:
                self._origin.value = origin

    def _report_listener_error(self, key: str, callback: Callable) -> None:
        """回调抛异常时的出口：打一份堆栈，然后继续跑别的回调。

        两点要知道：

        * 这是 ``traceback.print_exc()`` 直接打，**框架的异常钩子收不到它** ——
          ``sys.excepthook`` / ``threading.excepthook`` 只接"没人接的异常"，
          而这里已经被吃掉了。想让发行版也看得见（``console=False`` 时 stderr
          是 None），要么重写本方法把它接到自己的错误上报里（Qt 桥可以这么做），
          要么在应用侧接管 stderr。
        * ``sys.stderr is None`` 时先返回：Python 3.11+ 的 ``print_exc`` 遇到
          None 会安静地什么都不做，但 3.10 会抛 ``AttributeError`` —— 那会把
          "隔离"变成"整个派发炸掉"。

        Args:
            key: 出问题的配置键。
            callback: 抛异常的那个回调（只用来打出它的名字）。
        """
        if sys.stderr is None:
            return
        name = getattr(callback, "__qualname__", None) or repr(callback)
        print(f"配置回调抛异常（已隔离，其余回调照常）：键={key!r} 回调={name}",
              file=sys.stderr)
        traceback.print_exc()
