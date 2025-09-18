import sys
from PyQt5.QtWidgets import QWidget
from PyQt5.QtCore import Qt, pyqtSignal, QObject, pyqtSlot
from typing import Dict, Callable, List, Any, Optional
import logging

# 配置日志
logger = logging.getLogger(__name__)

# 常用事件类型定义
event_types = {
    'LOGIN_STATUS_CHANGED': 'login_status_changed',
    'BROWSER_CLOSED': 'browser_closed',
    'CONFIG_UPDATED': 'config_updated',
    'TASK_STARTED': 'task_started',
    'TASK_COMPLETED': 'task_completed',
    'RESOURCE_AVAILABLE': 'resource_available'
}

# ------------------------------
# 线程安全事件处理器
# ------------------------------
class ThreadSafeEventHandler(QObject):
    """线程安全的事件处理器，用于安全地桥接工作线程和UI线程"""
    safe_log_signal = pyqtSignal(str)
    safe_status_signal = pyqtSignal(str)
    safe_progress_signal = pyqtSignal(int, str)
    # 安全的模块间通信信号
    safe_inter_module_signal = pyqtSignal(str, str, dict)
    # 安全的任务完成信号
    safe_task_completed = pyqtSignal(str, bool, str)
    
    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        # 连接安全信号到UI更新方法
        self.safe_log_signal.connect(self.main_window.log)
        self.safe_status_signal.connect(self.main_window.set_status)
        self.safe_progress_signal.connect(self.main_window.set_progress)
        # 连接模块间通信信号
        if hasattr(self.main_window, 'on_inter_module_signal'):
            self.safe_inter_module_signal.connect(self.main_window.on_inter_module_signal)
        # 连接任务完成信号
        if hasattr(self.main_window, 'on_task_completed'):
            self.safe_task_completed.connect(self.main_window.on_task_completed)
    
    def emit_log(self, message):
        """发出线程安全的日志信号"""
        self.safe_log_signal.emit(message)
    
    def emit_status(self, status):
        """发出线程安全的状态信号"""
        self.safe_status_signal.emit(status)
    
    def emit_progress(self, progress, description):
        """发出线程安全的进度信号"""
        self.safe_progress_signal.emit(progress, description)
    
    def emit_inter_module_signal(self, sender_module: str, signal_name: str, data: dict):
        """发出线程安全的模块间通信信号"""
        self.safe_inter_module_signal.emit(sender_module, signal_name, data)
    
    def emit_task_completed(self, task_id: str, success: bool, message: str = ""):
        """发出线程安全的任务完成信号"""
        self.safe_task_completed.emit(task_id, success, message)

# ------------------------------
# 模块基类
# ------------------------------
class BaseModule(QWidget):
    """模块基类，提供通用功能"""
    log_signal = pyqtSignal(str)  # 日志信号
    status_signal = pyqtSignal(str)  # 状态信号
    progress_signal = pyqtSignal(int, str)  # 进度值+描述信号
    module_ready = pyqtSignal()  # 模块初始化完成信号
    config_changed = pyqtSignal(str, object)  # 配置变更信号

    def __init__(self, main_window, config: Dict):
        super().__init__()
        self.main_window = main_window
        self.config = config.copy()  # 复制配置避免直接修改
        self.is_running = False
        # 创建线程安全的事件处理器
        self.event_handler = ThreadSafeEventHandler(main_window)
        # 初始化配置管理器连接
        self.setup_config_manager()
        self.init_ui()
        self.setup_signals()
        
        # 初始化模块间通信系统
        self._event_subscribers = {}
        self._task_callbacks = {}
        self._message_queue = []
        self._pending_messages = {}
        
        # 注册到模块管理器（如果存在）
        if hasattr(self.main_window, 'module_manager'):
            self.main_window.module_manager.register_module(self.get_module_name(), self)

    def init_ui(self):
        """初始化模块UI，严格对应原始功能"""
        raise NotImplementedError("子类必须实现init_ui方法")

    def setup_config_manager(self):
        """设置配置管理器连接"""
        # 连接配置变更信号到主窗口的配置管理器
        if self.main_window and hasattr(self.main_window, 'config_manager'):
            self.config_changed.connect(self.main_window.config_manager.on_config_changed)
            # 连接配置管理器的配置变更信号到本模块
            self.main_window.config_manager.config_changed.connect(self.on_config_changed)
            self.log(f"已连接到配置管理器")
        else:
            self.log("警告: 未找到配置管理器")
    
    def setup_signals(self):
        """设置信号连接，确保日志和状态正确传递"""
        # 通过线程安全的事件处理器转发所有信号
        # 这样可以避免直接在不同线程间传递复杂对象
        self.log_signal.connect(self.event_handler.safe_log_signal)
        self.status_signal.connect(self.event_handler.safe_status_signal)
        self.progress_signal.connect(self.event_handler.safe_progress_signal)
        
        # 如果MainWindow支持模块间通信，则设置连接
        if hasattr(self.main_window, 'on_inter_module_signal') and hasattr(self.event_handler, 'safe_inter_module_signal'):
            self.event_handler.safe_inter_module_signal.connect(self._on_inter_module_signal)

    def start_task(self):
        """启动模块任务，严格遵循原始流程"""
        raise NotImplementedError("子类必须实现start_task方法")

    def stop_task(self):
        """停止模块任务，确保资源正确释放"""
        self.is_running = False
        self.log("任务已停止")

    def log(self, message: str):
        """模块内日志输出，包含模块标识"""
        self.log_signal.emit(f"[{self.get_module_name()}] {message}")

    def get_module_name(self) -> str:
        """获取模块名称，用于日志和标签页"""
        return self.__class__.__name__
    
    def on_config_changed(self, key: str, value: object):
        """处理配置变更
        
        子类可以重写此方法来处理特定的配置变更
        
        Args:
            key: 配置键
            value: 配置值
        """
        # 更新本地配置副本
        if key in self.config or value is not None:
            self.config[key] = value
            self.log(f"配置已更新: {key} = {value}")
    
    def update_config(self, key: str, value: object):
        """更新配置并通知配置管理器
        
        Args:
            key: 配置键
            value: 配置值
        """
        # 更新本地配置
        old_value = self.config.get(key)
        if old_value != value:
            self.config[key] = value
            # 发送配置变更信号
            self.config_changed.emit(key, value)
            self.log(f"已发送配置变更: {key} = {value}")
    
    def get_config(self, key: str, default=None):
        """获取配置值
        
        Args:
            key: 配置键
            default: 默认值
        
        Returns:
            配置值或默认值
        """
        return self.config.get(key, default)
    
    # ------------------------------
    # 增强的模块间通信功能
    # ------------------------------
    
    def publish_event(self, event_name: str, data: dict = None):
        """发布事件到所有订阅该事件的模块
        
        Args:
            event_name: 事件名称
            data: 事件数据
        """
        data = data or {}
        self.log(f"发布事件: {event_name}")
        logger.debug(f"模块 {self.get_module_name()} 发布事件: {event_name}，数据: {data}")
        
        # 通过事件处理器发送线程安全的模块间信号
        if hasattr(self.event_handler, 'emit_inter_module_signal'):
            self.event_handler.emit_inter_module_signal(self.get_module_name(), event_name, data)
    
    def subscribe_event(self, event_name: str, callback: Callable):
        """订阅特定事件
        
        Args:
            event_name: 要订阅的事件名称
            callback: 事件触发时的回调函数，接收sender_module, event_name, data三个参数
        """
        if event_name not in self._event_subscribers:
            self._event_subscribers[event_name] = []
        self._event_subscribers[event_name].append(callback)
        self.log(f"订阅事件: {event_name}")
        logger.debug(f"模块 {self.get_module_name()} 订阅事件: {event_name}")
    
    def unsubscribe_event(self, event_name: str, callback: Callable = None):
        """取消订阅事件
        
        Args:
            event_name: 要取消订阅的事件名称
            callback: 要取消的回调函数，None表示取消所有该事件的订阅
        """
        if event_name in self._event_subscribers:
            if callback:
                if callback in self._event_subscribers[event_name]:
                    self._event_subscribers[event_name].remove(callback)
                if not self._event_subscribers[event_name]:
                    del self._event_subscribers[event_name]
            else:
                del self._event_subscribers[event_name]
            self.log(f"取消订阅事件: {event_name}")
            logger.debug(f"模块 {self.get_module_name()} 取消订阅事件: {event_name}")
    
    def _on_inter_module_signal(self, sender_module: str, signal_name: str, data: dict):
        """处理接收到的模块间信号
        
        Args:
            sender_module: 发送模块的名称
            signal_name: 信号名称
            data: 信号数据
        """
        # 避免处理自己发送的信号
        if sender_module == self.get_module_name():
            return
        
        logger.debug(f"模块 {self.get_module_name()} 接收到来自 {sender_module} 的信号: {signal_name}")
        
        # 检查是否为定向消息
        target_module = data.get('_target_module')
        if target_module and target_module != self.get_module_name():
            # 不是发给本模块的消息，忽略
            return
        
        # 将消息加入队列
        self._message_queue.append((sender_module, signal_name, data))
        
        # 处理订阅了该事件的回调
        if signal_name in self._event_subscribers:
            for callback in self._event_subscribers[signal_name]:
                try:
                    callback(sender_module, signal_name, data)
                except Exception as e:
                    error_msg = f"处理事件 {signal_name} 的回调时出错: {str(e)}"
                    self.log(error_msg)
                    logger.error(error_msg)
    
    def send_message(self, target_module: str, message_type: str, data: dict = None):
        """发送定向消息到特定模块
        
        Args:
            target_module: 目标模块名称
            message_type: 消息类型
            data: 消息数据
        """
        data = data or {}
        data['_target_module'] = target_module
        data['_sender_module'] = self.get_module_name()
        
        self.log(f"发送消息到 {target_module}: {message_type}")
        logger.debug(f"模块 {self.get_module_name()} 发送消息到 {target_module}: {message_type}")
        
        # 通过事件处理器发送线程安全的模块间信号
        if hasattr(self.event_handler, 'emit_inter_module_signal'):
            self.event_handler.emit_inter_module_signal(self.get_module_name(), message_type, data)
    
    def call_module_method(self, module_name: str, method_name: str, *args, **kwargs):
        """调用其他模块的方法
        
        Args:
            module_name: 目标模块名称
            method_name: 要调用的方法名称
            *args, **kwargs: 方法参数
        
        Returns:
            方法调用的返回值，失败时返回None
        """
        if hasattr(self.main_window, 'module_manager'):
            module = self.main_window.module_manager.get_module(module_name)
            if module and hasattr(module, method_name):
                method = getattr(module, method_name)
                try:
                    self.log(f"调用模块 {module_name} 的方法: {method_name}")
                    logger.debug(f"模块 {self.get_module_name()} 调用模块 {module_name} 的方法: {method_name}")
                    return method(*args, **kwargs)
                except Exception as e:
                    error_msg = f"调用模块 {module_name} 的方法 {method_name} 时出错: {str(e)}"
                    self.log(error_msg)
                    logger.error(error_msg)
            else:
                self.log(f"模块 {module_name} 不存在或不包含方法 {method_name}")
                logger.warning(f"模块 {module_name} 不存在或不包含方法 {method_name}")
        return None
    
    def register_task_callback(self, task_id: str, callback: Callable):
        """注册任务完成回调
        
        Args:
            task_id: 任务ID
            callback: 任务完成时的回调函数，接收success, message两个参数
        """
        self._task_callbacks[task_id] = callback
        self.log(f"注册任务回调: {task_id}")
        logger.debug(f"模块 {self.get_module_name()} 注册任务回调: {task_id}")
    
    def notify_task_completed(self, task_id: str, success: bool, message: str = ""):
        """通知任务完成
        
        Args:
            task_id: 任务ID
            success: 任务是否成功
            message: 任务完成消息
        """
        status = "成功" if success else "失败"
        self.log(f"任务 {task_id} 已完成: {status}，消息: {message}")
        logger.debug(f"模块 {self.get_module_name()} 任务 {task_id} 已完成: {status}")
        
        # 通过事件处理器发送线程安全的任务完成信号
        if hasattr(self.event_handler, 'emit_task_completed'):
            self.event_handler.emit_task_completed(task_id, success, message)
        
        # 调用注册的回调
        if task_id in self._task_callbacks:
            try:
                self._task_callbacks[task_id](success, message)
                del self._task_callbacks[task_id]  # 移除已执行的回调
            except Exception as e:
                error_msg = f"执行任务 {task_id} 的回调时出错: {str(e)}"
                self.log(error_msg)
                logger.error(error_msg)
    
    def on_shared_resource_updated(self, key: str, value):
        """共享资源更新回调，子类可以重写此方法处理资源更新
        
        Args:
            key: 资源键
            value: 资源值
        """
        self.log(f"共享资源更新: {key} = {value}")
        logger.debug(f"模块 {self.get_module_name()} 共享资源更新: {key} = {value}")
        
        # 发布资源更新事件
        self.publish_event(event_types['RESOURCE_AVAILABLE'], {'resource_key': key, 'resource_value': value})
    
    def get_message_queue_size(self):
        """获取消息队列大小
        
        Returns:
            int: 消息队列中的消息数量
        """
        return len(self._message_queue)
    
    def clear_message_queue(self):
        """清空消息队列"""
        self._message_queue.clear()
        self.log("消息队列已清空")
    
    def get_shared_resource(self, key):
        """获取共享资源
        
        Args:
            key (str): 资源键
        
        Returns:
            资源值
        """
        if hasattr(self.main_window, 'module_manager'):
            return self.main_window.module_manager.get_shared_resource(key)
        return None
    
    def update_shared_resource(self, key, value):
        """更新共享资源
        
        Args:
            key (str): 资源键
            value: 资源值
        """
        if hasattr(self.main_window, 'module_manager'):
            self.main_window.module_manager.update_shared_resource(key, value)
            self.log(f"共享资源已更新: {key}")