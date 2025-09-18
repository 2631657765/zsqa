import sys
import os
import time
import json
import shutil
import random
import tempfile
import asyncio
from datetime import datetime
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QTabWidget, QWidget, 
    QVBoxLayout, QHBoxLayout, QPushButton, QLabel, 
    QTextEdit, QProgressBar, QFileDialog, QComboBox,
    QLineEdit, QGroupBox, QFormLayout, QMessageBox,
    QSplitter, QFrame, QListWidget, QListWidgetItem,
    QCheckBox, QSpinBox
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QObject, QSettings
from PyQt5.QtGui import QFont, QIcon, QTextCursor
import logging
from logging.handlers import RotatingFileHandler
from typing import Dict, List, Tuple, Optional, Callable
import atexit

# 导入工具模块
from utils import GLOBAL_TEMP_DIR, init_global_temp_dir

# 清理全局临时目录
def cleanup_global_temp_dir():
    """仅在程序退出时清理全局临时目录"""
    global GLOBAL_TEMP_DIR
    if GLOBAL_TEMP_DIR and os.path.exists(GLOBAL_TEMP_DIR):
        try:
            logging.info(f"正在清理全局临时目录: {GLOBAL_TEMP_DIR}")
            shutil.rmtree(GLOBAL_TEMP_DIR)
            logging.info("全局临时目录清理成功")
        except Exception as e:
            logging.error(f"清理全局临时目录失败: {str(e)}")

# 注册程序退出时的清理函数
atexit.register(cleanup_global_temp_dir)

# 初始化全局临时目录
init_global_temp_dir()

# 导入Playwright相关模块
from playwright_browser_manager import get_browser_pool_manager, get_shared_browser, get_shared_page, release_shared_browser, close_all_browsers
from playwright_product_uploader import PlaywrightProductUploader

# 导入统一配置管理模块
from 配置管理 import global_config_manager

# 导入使用Playwright的登录模块
from login_module_playwright import LoginModule

# 配置日志
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# 导入模块基类
from 模块基类 import BaseModule, ThreadSafeEventHandler

# 预声明模块类以避免循环引用
def ProductUploadModule(*args, **kwargs):
    from 主界面 import ProductUploadModule as RealProductUploadModule
    return RealProductUploadModule(*args, **kwargs)

def ImageTranslationModule(*args, **kwargs):
    from 主界面 import ImageTranslationModule as RealImageTranslationModule
    return RealImageTranslationModule(*args, **kwargs)


class ModuleManager:
    """模块管理器，负责模块注册与资源共享"""
    def __init__(self, main_window):
        self.main_window = main_window
        self.modules = {}  # 存储已注册模块 {模块名称: 模块实例}
        self.shared_resources = {
            "browser": None,  # 共享浏览器实例
            "context": None,  # Playwright上下文实例
            "login_state": False,  # 登录状态
            "cookies": None,  # 共享Cookie
            "user_data_dir": None,  # 共享用户数据目录
            "playwright_manager": None,  # Playwright浏览器管理器
            "user_info": None  # 用户信息
        }
        # 使用全局配置管理器
        self.config_manager = global_config_manager
        
        # 初始化Playwright管理器
        self.init_playwright_manager()
        
    def init_playwright_manager(self):
        """初始化Playwright浏览器管理器（异步初始化，在需要时自动完成）"""
        try:
            # 由于BrowserPoolManager使用异步API，我们不在这里直接初始化
            # 而是在需要时通过异步函数获取管理器实例
            logger.info("Playwright浏览器管理器配置完成")
        except Exception as e:
            logger.error(f"配置Playwright管理器失败: {str(e)}")
        # 导入旧配置
        self.config_manager.import_old_configs()

    def register_module(self, *args):
        """注册模块，支持两种调用方式：
        1. register_module(module_class) - 自动创建实例
        2. register_module(module_name, module_instance) - 直接注册实例
        """
        try:
            if len(args) == 1:
                # 方式1: 传入模块类，自动创建实例
                module_class = args[0]
                # 获取模块名称（用于配置管理）
                module_name = module_class.__name__
                # 获取模块特定配置
                module_config = self.config_manager.get_config(module_name)
                # 创建模块实例
                module_instance = module_class(
                    main_window=self.main_window,
                    config=module_config
                )
                # 注册模块配置引用，实现自动同步
                self.config_manager.register_module_config(module_name, module_config)
                # 存储模块实例
                display_name = module_instance.get_module_name()
                self.modules[display_name] = module_instance
                # 添加到界面
                self.main_window.add_module_tab(module_instance, display_name)
                self.main_window.log(f"模块注册成功: {display_name}")
                return module_instance
            elif len(args) == 2:
                # 方式2: 直接传入模块名称和实例
                module_name, module_instance = args
                # 存储模块实例
                self.modules[module_name] = module_instance
                # 添加到界面
                self.main_window.add_module_tab(module_instance, module_name)
                self.main_window.log(f"模块注册成功: {module_name}")
                return module_instance
            else:
                raise ValueError(f"register_module() takes 1 or 2 positional arguments but {len(args)+1} were given")
        except Exception as e:
            self.main_window.log(f"模块注册失败: {str(e)}")
            return None
            
    def get_shared_resource(self, key):
        """获取共享资源"""
        if key in self.shared_resources:
            return self.shared_resources[key]
        logger.warning(f"尝试获取不存在的共享资源: {key}")
        return None
        
    def update_shared_resource(self, key, value):
        """更新共享资源，并通知相关模块"""
        self.shared_resources[key] = value
        logger.info(f"已更新共享资源: {key}")
        # 通知依赖该资源的模块
        if key == "browser" or key == "login_state":
            for module in self.modules.values():
                if hasattr(module, "on_shared_resource_updated"):
                    module.on_shared_resource_updated(key, value)
        
    def clear_shared_resources(self):
        """清理所有共享资源"""
        for key in self.shared_resources:
            self.shared_resources[key] = None
        logger.info("已清理所有共享资源")

    def get_module(self, module_name: str):
        """获取已注册模块实例，增强健壮性"""
        # 尝试直接获取
        module = self.modules.get(module_name)
        if module:
            return module
        
        # 如果直接获取失败，尝试通过实例类名匹配
        for name, instance in self.modules.items():
            if hasattr(instance, '__class__') and instance.__class__.__name__ == module_name:
                logger.info(f"通过类名匹配找到模块: {module_name}")
                return instance
        
        logger.warning(f"未找到模块: {module_name}")
        return None

    def get_all_shared_resources(self):
        """获取所有共享资源的副本，用于调试"""
        return self.shared_resources.copy()

    def save_all_configs(self):
        """保存所有模块的配置"""
        return self.config_manager.save_config()


# ------------------------------
# 主窗口实现（全局控制中心）
# ------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        # 使用全局配置管理器
        self.config_manager = global_config_manager
        # 连接配置变更信号
        self.config_manager.config_changed.connect(self.on_config_changed)
        
        # 初始化主界面配置
        self.main_config = self.config_manager.get_config('main')
        
        self.init_ui()
        self.setup_logger()
        self.init_module_manager()

    def on_config_changed(self, module_name, changed_items):
        """处理配置变更"""
        self.log(f"配置已变更 - 模块: {module_name}, 变更项: {changed_items}")
        # 这里可以添加特定的配置变更处理逻辑
        if module_name == 'main' and 'log_level' in changed_items:
            self.update_log_level(changed_items['log_level'])

    def browse_file(self, line_edit, title, filter_str):
        """浏览文件"""
        file_path, _ = QFileDialog.getOpenFileName(self, title, "", filter_str)
        if file_path:
            line_edit.setText(file_path)

    def save_config(self):
        """保存配置到文件 - 使用统一配置管理系统"""
        try:
            # 更新主界面配置
            lang_index = self.paddleocr_lang_combo.currentIndex()
            if lang_index == 0:
                self.main_config["paddleocr_lang"] = "ch"
                self.main_config["easyocr_lang"] = "ch_sim"
            elif lang_index == 1:
                self.main_config["paddleocr_lang"] = "en"
                self.main_config["easyocr_lang"] = "en"
            elif lang_index == 2:
                self.main_config["paddleocr_lang"] = "multilingual"
                self.main_config["easyocr_lang"] = ["ch_sim", "en"]  # EasyOCR多语言支持数组格式
            
            self.main_config["paddleocr_use_gpu"] = self.paddleocr_gpu_check.isChecked()
            self.main_config["easyocr_use_gpu"] = self.paddleocr_gpu_check.isChecked()
            
            # 保存无头模式配置
            if hasattr(self, 'headless_mode_check'):
                self.main_config["headless_mode"] = self.headless_mode_check.isChecked()
                
            # 调用全局配置管理器保存所有配置
            success = self.config_manager.save_config()
            
            if success:
                config_path = self.config_manager.config_file
                self.log(f"配置已保存到 {config_path}")
                QMessageBox.information(self, "成功", f"配置已成功保存到 {config_path}")
            else:
                QMessageBox.warning(self, "失败", "配置保存失败，请检查日志")
        except Exception as e:
            error_msg = f"保存配置失败: {str(e)}"
            self.log(error_msg)
            QMessageBox.warning(self, "失败", error_msg)
        

    def init_ui(self):
        """初始化主窗口UI，提供全局操作界面"""
        self.setWindowTitle("🚀 自动上品工具整合平台")
        self.setGeometry(100, 100, 1400, 900)
        self.setMinimumSize(1200, 700)
        
        # 设置现代化样式
        self.setStyleSheet("""
            QMainWindow {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #f8f9fa, stop:1 #e9ecef);
                color: #212529;
            }
            QTabWidget::pane {
                border: 1px solid #dee2e6;
                background: white;
                border-radius: 8px;
            }
            QTabBar::tab {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #f8f9fa, stop:1 #e9ecef);
                border: 1px solid #dee2e6;
                padding: 12px 20px;
                margin-right: 2px;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                font-weight: 500;
                color: #495057;
            }
            QTabBar::tab:selected {
                background: white;
                border-bottom: 2px solid #007bff;
                color: #007bff;
                font-weight: 600;
            }
            QTabBar::tab:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #e3f2fd, stop:1 #f3e5f5);
            }
        """)

        # 主布局
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)

        # 顶部工具栏
        tool_layout = QHBoxLayout()
        tool_layout.setSpacing(15)
        tool_layout.setContentsMargins(20, 15, 20, 15)
        
        self.save_config_btn = QPushButton("💾 保存配置")
        self.save_config_btn.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #007bff, stop:1 #0056b3);
                color: white;
                border: none;
                padding: 12px 24px;
                border-radius: 6px;
                font-weight: 600;
                font-size: 14px;
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #0056b3, stop:1 #004085);
                transform: translateY(-1px);
            }
            QPushButton:pressed {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #004085, stop:1 #003d82);
            }
        """)
        
        # 添加调试信息输出
        def on_save_clicked():
            self.log("保存配置按钮被点击")
            self.log(f"当前配置文件路径: {self.config_manager.config_file}")
            self.save_config()
        
        self.save_config_btn.clicked.connect(on_save_clicked)
        self.save_config_btn.setEnabled(True)
        
        self.export_log_btn = QPushButton("📄 导出日志")
        self.export_log_btn.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #28a745, stop:1 #1e7e34);
                color: white;
                border: none;
                padding: 12px 24px;
                border-radius: 6px;
                font-weight: 600;
                font-size: 14px;
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #1e7e34, stop:1 #155724);
                transform: translateY(-1px);
            }
            QPushButton:pressed {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #155724, stop:1 #0d4f1c);
            }
        """)
        self.export_log_btn.clicked.connect(self.export_log)
        
        tool_layout.addWidget(self.save_config_btn)
        tool_layout.addWidget(self.export_log_btn)
        tool_layout.addStretch()
        main_layout.addLayout(tool_layout)
        
        # 配置区域 - 全局配置
        config_group = QGroupBox("⚙️ 全局配置")
        config_group.setStyleSheet("""
            QGroupBox {
                font-weight: 600;
                font-size: 16px;
                color: #495057;
                border: 2px solid #dee2e6;
                border-radius: 10px;
                margin-top: 10px;
                padding-top: 15px;
                background: white;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 15px;
                padding: 0 10px 0 10px;
                background: white;
            }
        """)
        config_layout = QHBoxLayout()
        config_layout.setSpacing(20)
        config_layout.setContentsMargins(20, 20, 20, 20)
        
        # PaddleOCR配置
        paddleocr_layout = QFormLayout()
        
        # 识别语言选择
        paddleocr_lang_label = QLabel("🌐 识别语言:")
        paddleocr_lang_label.setStyleSheet("font-weight: 600; color: #495057; font-size: 14px;")
        self.paddleocr_lang_combo = QComboBox()
        self.paddleocr_lang_combo.setStyleSheet("""
            QComboBox {
                padding: 8px 12px;
                border: 2px solid #dee2e6;
                border-radius: 6px;
                background: white;
                font-size: 14px;
                min-width: 200px;
            }
            QComboBox:hover {
                border-color: #007bff;
            }
            QComboBox:focus {
                border-color: #007bff;
                outline: none;
            }
            QComboBox::drop-down {
                border: none;
                width: 20px;
            }
            QComboBox::down-arrow {
                image: none;
                border-left: 5px solid transparent;
                border-right: 5px solid transparent;
                border-top: 5px solid #6c757d;
                margin-right: 5px;
            }
        """)
        self.paddleocr_lang_combo.addItems(["🇨🇳 中文 (ch)", "🇺🇸 英文 (en)", "🌍 多语言 (multilingual)"])
        # 根据配置设置当前选中项
        lang_config = self.main_config.get("paddleocr_lang", "ch")
        if lang_config == "en":
            self.paddleocr_lang_combo.setCurrentIndex(1)
        elif lang_config == "multilingual":
            self.paddleocr_lang_combo.setCurrentIndex(2)
        
        # GPU加速选项
        paddleocr_gpu_label = QLabel("🚀 使用GPU加速:")
        paddleocr_gpu_label.setStyleSheet("font-weight: 600; color: #495057; font-size: 14px;")
        self.paddleocr_gpu_check = QCheckBox()
        self.paddleocr_gpu_check.setStyleSheet("""
            QCheckBox {
                font-size: 14px;
                color: #495057;
            }
            QCheckBox::indicator {
                width: 18px;
                height: 18px;
                border: 2px solid #dee2e6;
                border-radius: 4px;
                background: white;
            }
            QCheckBox::indicator:checked {
                background: #007bff;
                border-color: #007bff;
                image: url(data:image/svg+xml;base64,PHN2ZyB3aWR0aD0iMTIiIGhlaWdodD0iMTIiIHZpZXdCb3g9IjAgMCAxMiAxMiIgZmlsbD0ibm9uZSIgeG1sbnM9Imh0dHA6Ly93d3cudzMub3JnLzIwMDAvc3ZnIj4KPHBhdGggZD0iTTEwIDNMNC41IDguNUwyIDYiIHN0cm9rZT0id2hpdGUiIHN0cm9rZS13aWR0aD0iMiIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIi8+Cjwvc3ZnPgo=);
            }
            QCheckBox::indicator:hover {
                border-color: #007bff;
            }
        """)
        self.paddleocr_gpu_check.setChecked(self.main_config.get("paddleocr_use_gpu", False))
        
        # 无头模式选项
        headless_mode_label = QLabel("👻 无头模式:")
        headless_mode_label.setStyleSheet("font-weight: 600; color: #495057; font-size: 14px;")
        self.headless_mode_check = QCheckBox()
        self.headless_mode_check.setStyleSheet("""
            QCheckBox {
                font-size: 14px;
                color: #495057;
            }
            QCheckBox::indicator {
                width: 18px;
                height: 18px;
                border: 2px solid #dee2e6;
                border-radius: 4px;
                background: white;
            }
            QCheckBox::indicator:checked {
                background: #28a745;
                border-color: #28a745;
                image: url(data:image/svg+xml;base64,PHN2ZyB3aWR0aD0iMTIiIGhlaWdodD0iMTIiIHZpZXdCb3g9IjAgMCAxMiAxMiIgZmlsbD0ibm9uZSIgeG1sbnM9Imh0dHA6Ly93d3cudzMub3JnLzIwMDAvc3ZnIj4KPHBhdGggZD0iTTEwIDNMNC41IDguNUwyIDYiIHN0cm9rZT0id2hpdGUiIHN0cm9rZS13aWR0aD0iMiIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIi8+Cjwvc3ZnPgo=);
            }
            QCheckBox::indicator:hover {
                border-color: #28a745;
            }
        """)
        self.headless_mode_check.setChecked(self.main_config.get("headless_mode", False))
        
        paddleocr_layout.addRow(paddleocr_lang_label, self.paddleocr_lang_combo)
        paddleocr_layout.addRow(paddleocr_gpu_label, self.paddleocr_gpu_check)
        paddleocr_layout.addRow(headless_mode_label, self.headless_mode_check)
        
        config_layout.addLayout(paddleocr_layout)
        config_layout.addStretch()
        config_group.setLayout(config_layout)
        main_layout.addWidget(config_group)

        # 状态栏
        self.statusBar = self.statusBar()
        self.statusBar.setStyleSheet("""
            QStatusBar {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #f8f9fa, stop:1 #e9ecef);
                border-top: 1px solid #dee2e6;
                color: #495057;
                font-weight: 500;
                padding: 5px;
            }
        """)
        self.statusBar.showMessage("✅ 就绪")
        
        # 进度条
        self.progress_bar = QProgressBar()
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                border: 2px solid #dee2e6;
                border-radius: 8px;
                text-align: center;
                font-weight: 600;
                background: white;
                min-height: 20px;
            }
            QProgressBar::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 #007bff, stop:1 #0056b3);
                border-radius: 6px;
            }
        """)
        self.progress_bar.setMaximumWidth(300)
        self.progress_bar.setMaximum(100)
        self.statusBar.addPermanentWidget(self.progress_bar)

        # 模块标签页 - 核心容器
        self.tab_widget = QTabWidget()

        # 日志区域 - 全局可见
        log_group = QGroupBox("📋 操作日志")
        log_group.setStyleSheet("""
            QGroupBox {
                font-weight: 600;
                font-size: 16px;
                color: #495057;
                border: 2px solid #dee2e6;
                border-radius: 10px;
                margin-top: 10px;
                padding-top: 15px;
                background: white;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 15px;
                padding: 0 10px 0 10px;
                background: white;
            }
        """)
        log_layout = QVBoxLayout()
        log_layout.setContentsMargins(15, 20, 15, 15)
        self.log_text = QTextEdit()
        self.log_text.setStyleSheet("""
            QTextEdit {
                border: 2px solid #dee2e6;
                border-radius: 8px;
                background: #f8f9fa;
                font-family: 'Consolas', 'Monaco', monospace;
                font-size: 13px;
                padding: 10px;
                color: #212529;
            }
            QTextEdit:focus {
                border-color: #007bff;
                outline: none;
            }
        """)
        self.log_text.setReadOnly(True)
        log_layout.addWidget(self.log_text)
        log_group.setLayout(log_layout)
        
        # 分割器（调整标签页和日志区域的高度）
        splitter = QSplitter(Qt.Vertical)
        splitter.setStyleSheet("""
            QSplitter::handle {
                background: #dee2e6;
                height: 3px;
                border-radius: 1px;
            }
            QSplitter::handle:hover {
                background: #007bff;
            }
        """)
        splitter.addWidget(self.tab_widget)
        splitter.addWidget(log_group)
        splitter.setSizes([700, 250])  # 初始大小比例
        main_layout.addWidget(splitter)

    def setup_logger(self):
        """配置日志系统，确保所有模块日志统一记录"""
        logger = logging.getLogger()
        logger.setLevel(logging.INFO)
        
        # 确保导入必要的模块
        from PyQt5.QtCore import QThread, QObject, pyqtSignal
        
        # 线程安全的UI更新辅助类
        class UiUpdateHelper(QObject):
            update_signal = pyqtSignal(str)
            
            def __init__(self, text_edit):
                super().__init__()
                self.text_edit = text_edit
                self.update_signal.connect(self._update_ui)
                
            def _update_ui(self, text):
                if self.text_edit and not self.text_edit.isHidden():
                    self.text_edit.append(text)
                    self.text_edit.ensureCursorVisible()
                    
        # 日志处理器：输出到界面
        class QTextEditHandler(logging.Handler):
            def __init__(self, text_edit):
                super().__init__()
                self.text_edit = text_edit
                self.helper = UiUpdateHelper(text_edit)
                # 确保处理器只在主线程中创建
                self.main_thread_id = QThread.currentThreadId()

            def emit(self, record):
                msg = self.format(record)
                # 无论在哪个线程，都通过信号槽机制更新UI
                self.helper.update_signal.emit(msg)

        # 添加界面日志处理器
        qt_handler = QTextEditHandler(self.log_text)
        qt_handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
        logger.addHandler(qt_handler)

        # 添加文件日志处理器（直接设置日志路径为默认值，避免配置问题）
        log_folder = './logs'  # 直接使用默认日志路径，避免配置问题
        # 确保日志文件夹存在
        os.makedirs(log_folder, exist_ok=True)
        file_handler = RotatingFileHandler(
            os.path.join(log_folder, "app.log"),
            maxBytes=1024*1024*5,
            backupCount=5,
            encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s'))
        logger.addHandler(file_handler)

    def init_module_manager(self):
        """初始化模块管理器，按依赖顺序注册模块"""
        self.log("开始初始化模块管理器...")
        self.module_manager = ModuleManager(self)
        
        # 为每个模块设置默认配置，避免初始化时出现KeyError
        default_configs = {
            "LoginModule": {
                "username": "",
                "password": "",
                "auto_login": False,
                "headless_mode": False,
                "driver_path": os.path.join(os.path.dirname(__file__), 'EdgeDriver', 'msedgedriver.exe')
            },

            "ProductUploadModule": {
                "stock_folder": r"C:\Users\Administrator\Desktop\自动上品\商品库存\执照库存",
                "supplement_folder": r"C:\Users\Administrator\Desktop\自动上品\商品补充",
                "processed_folder": r"C:\Users\Administrator\Desktop\自动上品\商品补充\已处理",
                "log_folder": r"C:\Users\Administrator\Desktop\自动上品\商品库存\日志",
                "batch_size": 8,
                "products_per_hour": 8,
                "upload_hours": [9, 21]
            },
            "ImageTranslationModule": {
                "image_source_lang": "ch_sim",
                "image_target_lang": "en",
                "use_gpu": False,
                "image_output_folder": r"C:\Users\Administrator\Desktop\自动上品\翻译结果"
            }
        }
        
        # 按依赖顺序注册模块：登录模块 → 自动上品模块 → 图片翻译模块
        self.log("尝试注册登录模块...")
        # 确保登录模块有默认配置
        login_config = self.config_manager.get_config("LoginModule")
        config_to_update = {}
        for key, value in default_configs["LoginModule"].items():
            if key not in login_config:
                config_to_update[key] = value
        if config_to_update:
            self.config_manager.set_configs("LoginModule", config_to_update)
        login_module = self.module_manager.register_module(LoginModule)
        if login_module:
            self.log(f"登录模块注册成功，模块名称: {login_module.get_module_name()}")
        else:
            self.log("登录模块注册失败")
        
        self.log("尝试注册自动上品模块...")
        # 确保自动上品模块有默认配置
        upload_config = self.config_manager.get_config("ProductUploadModule")
        config_to_update = {}
        for key, value in default_configs["ProductUploadModule"].items():
            if key not in upload_config:
                config_to_update[key] = value
        if config_to_update:
            self.config_manager.set_configs("ProductUploadModule", config_to_update)
        upload_module = self.module_manager.register_module(ProductUploadModule)
        if upload_module:
            self.log(f"自动上品模块注册成功，模块名称: {upload_module.get_module_name()}")
        else:
            self.log("自动上品模块注册失败")
        
        self.log("尝试注册图片翻译模块...")
        # 确保图片翻译模块有默认配置
        translation_config = self.config_manager.get_config("ImageTranslationModule")
        config_to_update = {}
        for key, value in default_configs["ImageTranslationModule"].items():
            if key not in translation_config:
                config_to_update[key] = value
        if config_to_update:
            self.config_manager.set_configs("ImageTranslationModule", config_to_update)
        translation_module = self.module_manager.register_module(ImageTranslationModule)
        if translation_module:
            self.log(f"图片翻译模块注册成功，模块名称: {translation_module.get_module_name()}")
        else:
            self.log("图片翻译模块注册失败")
        
        self.log(f"模块注册完成，已注册模块数量: {len(self.module_manager.modules)}")
        self.log(f"已注册模块列表: {list(self.module_manager.modules.keys())}")

    def add_module_tab(self, module_widget: QWidget, module_name: str):
        """添加模块标签页"""
        self.tab_widget.addTab(module_widget, module_name)

    def log(self, message: str):
        """输出日志到界面和文件"""
        logging.info(message)

    def set_status(self, status: str):
        """更新状态栏信息"""
        self.statusBar.showMessage(status)

    def set_progress(self, value: int, desc: str = ""):
        """更新进度条和描述"""
        self.progress_bar.setValue(value)
        if desc:
            self.statusBar.showMessage(desc)
    
    def on_inter_module_signal(self, sender_module: str, signal_name: str, data: dict):
        """处理模块间通信信号
        
        Args:
            sender_module: 发送模块名称
            signal_name: 信号名称
            data: 信号数据
        """
        # 记录接收到的信号
        logging.debug(f"主窗口接收到模块间信号 - 发送者: {sender_module}, 信号: {signal_name}, 数据: {data}")
        
        # 特殊信号处理
        if signal_name == 'browser_closed':
            # 浏览器关闭信号，通知所有相关模块
            self.log(f"检测到浏览器关闭信号，来自: {sender_module}")
            # 清理共享资源中的浏览器相关资源
            self.module_manager.update_shared_resource('browser', None)
            self.module_manager.update_shared_resource('context', None)
            self.module_manager.update_shared_resource('cookies', None)
            self.module_manager.update_shared_resource('login_state', False)
            
            for module in self.module_manager.modules.values():
                if hasattr(module, 'on_browser_closed'):
                    try:
                        module.on_browser_closed()
                    except Exception as e:
                        self.log(f"通知模块 {module.get_module_name()} 浏览器关闭事件时出错: {str(e)}")
        elif signal_name == 'login_status_changed':
            # 登录状态变更信号
            login_state = data.get('login_state', False)
            self.log(f"登录状态已变更: {'已登录' if login_state else '未登录'}")
            
            # 更新共享资源
            self.module_manager.update_shared_resource('login_state', login_state)
            if login_state:
                # 登录成功时，更新其他相关资源
                if 'cookies' in data:
                    self.module_manager.update_shared_resource('cookies', data['cookies'])
                if 'user_data_dir' in data:
                    self.module_manager.update_shared_resource('user_data_dir', data['user_data_dir'])
                if 'browser' in data:
                    self.module_manager.update_shared_resource('browser', data['browser'])
                if 'context' in data:
                    self.module_manager.update_shared_resource('context', data['context'])
            else:
                # 登录失败时，清理相关资源
                self.module_manager.update_shared_resource('cookies', None)
                self.module_manager.update_shared_resource('user_data_dir', None)
                self.module_manager.update_shared_resource('browser', None)
                self.module_manager.update_shared_resource('context', None)
        
        # 通用处理：将信号转发给所有订阅了该信号的模块
        for module in self.module_manager.modules.values():
            # 避免转发给发送者
            if module.get_module_name() == sender_module:
                continue
            
            # 通过模块内部的_on_inter_module_signal方法处理信号
            if hasattr(module, '_on_inter_module_signal'):
                try:
                    module._on_inter_module_signal(sender_module, signal_name, data)
                except Exception as e:
                    self.log(f"转发信号 {signal_name} 到模块 {module.get_module_name()} 时出错: {str(e)}")
    
    def on_task_completed(self, task_id: str, success: bool, message: str = ""):
        """处理任务完成信号
        
        Args:
            task_id: 任务ID
            success: 任务是否成功
            message: 任务完成消息
        """
        status = "成功" if success else "失败"
        self.log(f"任务 {task_id} 已完成: {status}")
        if message:
            self.log(f"任务消息: {message}")
            
        # 更新状态栏显示任务完成信息
        self.set_status(f"任务 {task_id} 已完成: {status}")

    def export_log(self):
        """导出日志到文件"""
        log_content = self.log_text.toPlainText()
        if not log_content:
            QMessageBox.information(self, "提示", "日志为空，无需导出")
            return
            
        file_path, _ = QFileDialog.getSaveFileName(
            self, "导出日志", 
            os.path.join(self.main_config["log_folder"], f"log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"),
            "文本文件 (*.txt)"
        )
        
        if file_path:
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(log_content)
                QMessageBox.information(self, "成功", f"日志已导出到 {file_path}")
            except Exception as e:
                QMessageBox.warning(self, "失败", f"导出日志失败: {str(e)}")

    def closeEvent(self, event):
        """关闭窗口时确保所有资源正确释放"""
        # 检查是否有运行中的任务
        running_modules = [name for name, module in self.module_manager.modules.items() if module.is_running]
        if running_modules:
            reply = QMessageBox.question(
                self, "确认关闭", 
                f"以下模块仍在运行中：{', '.join(running_modules)}\n关闭将终止所有操作，是否继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return
        
        # 停止所有模块
        for module in self.module_manager.modules.values():
            module.stop_task()
        
        # 关闭Playwright资源
        playwright_manager = self.module_manager.get_shared_resource("playwright_manager")
        if playwright_manager:
            try:
                playwright_manager.close()
                self.log("已关闭Playwright管理器资源")
            except Exception as e:
                self.log(f"关闭Playwright管理器资源失败: {str(e)}")
        
        # 关闭浏览器 - 直接调用LoginModule的close_browser方法
        login_module = self.module_manager.get_module("LoginModule")
        if login_module:
            try:
                login_module.close_browser()
                self.log("已调用登录模块关闭浏览器")
            except Exception as e:
                self.log(f"通过登录模块关闭浏览器失败: {str(e)}")
        
        # 额外安全检查：尝试直接关闭shared_resources中的浏览器
        browser = self.module_manager.get_shared_resource("browser")
        if browser:
            try:
                browser.quit()
                self.log("已关闭shared_resources中的浏览器进程")
            except Exception as e:
                self.log(f"关闭shared_resources中的浏览器失败: {str(e)}")
        
        event.accept()





# ------------------------------
# 自动上品模块实现（使用Playwright替代Selenium）
# ------------------------------
class ProductUploadModule(BaseModule):
    """自动上品模块，使用Playwright替代Selenium实现商品上传功能"""
    def __init__(self, main_window, config):
        super().__init__(main_window, config)
        self.browser = None
        self.upload_thread = None
        self.playwright_manager = None
        self.product_uploader = None
        self.login_state = False
        self.cookies = None
        self.user_data_dir = None
        
        # 注册配置变更信号，确保UI与配置同步
        if hasattr(self.main_window.config_manager, 'config_changed'):
            self.main_window.config_manager.config_changed.connect(self.on_config_changed)
            
        # 创建Playwright上传器
        try:
            # 获取playwright_manager
            playwright_manager = None
            if hasattr(self.main_window, 'module_manager'):
                playwright_manager = self.main_window.module_manager.get_shared_resource('playwright_manager')
            
            self.product_uploader = PlaywrightProductUploader(
                playwright_manager=playwright_manager,
                main_window=self.main_window
            )
            # 连接上传器的信号
            if hasattr(self.product_uploader, 'log_signal'):
                self.product_uploader.log_signal.connect(self.log)
            if hasattr(self.product_uploader, 'progress_signal'):
                # 创建一个中间槽函数来处理信号参数不匹配的问题
                self.product_uploader.progress_signal.connect(self.on_progress_update)
                # 连接浏览器关闭信号
                if hasattr(self.product_uploader, 'browser_closed_signal'):
                    self.product_uploader.browser_closed_signal.connect(self.on_browser_closed)
        except Exception as e:
            self.log(f"创建Playwright上传器失败: {str(e)}")
        
        # 订阅登录状态变更和浏览器关闭事件
        self.subscribe_event('login_status_changed', self.on_login_status_changed)
        self.subscribe_event('browser_closed', self.on_browser_closed_event)
    
    def on_progress_update(self, progress):
        """处理上传进度更新，将单个int参数转换为(int, QString)格式"""
        self.progress_signal.emit(progress, f"上传进度: {progress}%")
    
    def on_browser_closed(self):
        """处理浏览器关闭事件"""
        self.log("检测到浏览器已关闭")
        # 更新UI状态
        self.stop_btn.setEnabled(False)
        self.start_btn.setEnabled(True)
        
        # 重置运行状态
        if hasattr(self, 'is_running'):
            self.is_running = False
            self.status_signal.emit(False)  # 发送状态更新信号
        
        # 通过事件系统发布浏览器关闭事件
        self.publish_event('browser_closed', {'source': 'upload_module'})
    
    def on_browser_closed_event(self, sender_module, event_name, data):
        """处理来自其他模块的浏览器关闭事件"""
        self.log(f"从{sender_module}收到浏览器关闭事件")
        # 更新UI状态
        self.stop_btn.setEnabled(False)
        self.start_btn.setEnabled(True)
        
        # 重置运行状态
        if hasattr(self, 'is_running'):
            self.is_running = False
            self.status_signal.emit(False)  # 发送状态更新信号
        
        # 清除本地存储的登录状态
        self.login_state = False
        self.cookies = None
        self.user_data_dir = None
    
    def on_login_status_changed(self, sender_module, event_name, data):
        """处理登录状态变更事件"""
        self.log(f"从{sender_module}收到登录状态变更事件: {data.get('login_state', False)}")
        # 更新本地存储的登录状态
        self.login_state = data.get('login_state', False)
        self.cookies = data.get('cookies')
        self.user_data_dir = data.get('user_data_dir')
        
        # 从模块管理器获取最新的共享资源
        if hasattr(self.main_window, 'module_manager'):
            self.cookies = self.main_window.module_manager.get_shared_resource('cookies')
            self.user_data_dir = self.main_window.module_manager.get_shared_resource('user_data_dir')
            browser = self.main_window.module_manager.get_shared_resource('browser')
            context = self.main_window.module_manager.get_shared_resource('context')
            
            # 更新本地存储的浏览器资源
            if browser:
                self.browser = browser
            if context:
                self.context = context
        
        # 如果登录状态变为已登录，启用开始按钮
        if self.login_state:
            self.log("用户已登录，可以开始上品任务")
            self.log(f"可用资源 - Cookie: {len(self.cookies) if self.cookies else 0}个, 用户数据目录: {self.user_data_dir}")
            self.start_btn.setEnabled(True)
        else:
            # 如果登录状态变为未登录，停止当前任务
            self.log("用户未登录或登录已失效")
            if self.is_running:
                self.stop_task()

    def init_ui(self):
        """初始化自动上品模块UI，严格对应原始功能"""
        layout = QVBoxLayout(self)
        
        # 文件夹配置
        folder_group = QGroupBox("文件夹配置")
        folder_layout = QFormLayout()
        
        # 库存文件夹
        stock_layout = QHBoxLayout()
        self.stock_folder_edit = QLineEdit(self.config.get("stock_folder", r"C:\Users\Administrator\Desktop\自动上品\商品库存\执照库存"))
        self.browse_stock_btn = QPushButton("浏览...")
        self.browse_stock_btn.clicked.connect(lambda: self.browse_folder(self.stock_folder_edit, "stock_folder"))
        stock_layout.addWidget(self.stock_folder_edit)
        stock_layout.addWidget(self.browse_stock_btn)
        
        # 补充文件夹
        supplement_layout = QHBoxLayout()
        self.supplement_folder_edit = QLineEdit(self.config.get("supplement_folder", r"C:\Users\Administrator\Desktop\自动上品\商品补充"))
        self.browse_supplement_btn = QPushButton("浏览...")
        self.browse_supplement_btn.clicked.connect(lambda: self.browse_folder(self.supplement_folder_edit, "supplement_folder"))
        supplement_layout.addWidget(self.supplement_folder_edit)
        supplement_layout.addWidget(self.browse_supplement_btn)
        
        # 已处理文件夹
        processed_layout = QHBoxLayout()
        self.processed_folder_edit = QLineEdit(self.config.get("processed_folder", r"C:\Users\Administrator\Desktop\自动上品\商品补充\已处理"))
        self.browse_processed_btn = QPushButton("浏览...")
        self.browse_processed_btn.clicked.connect(lambda: self.browse_folder(self.processed_folder_edit, "processed_folder"))
        processed_layout.addWidget(self.processed_folder_edit)
        processed_layout.addWidget(self.browse_processed_btn)
        
        folder_layout.addRow("库存文件夹:", stock_layout)
        folder_layout.addRow("补充文件夹:", supplement_layout)
        folder_layout.addRow("已处理文件夹:", processed_layout)
        folder_group.setLayout(folder_layout)
        
        # 上品参数设置
        param_group = QGroupBox("上品参数")
        param_layout = QFormLayout()
        
        self.batch_size_spin = QSpinBox()
        self.batch_size_spin.setRange(1, 50)
        self.batch_size_spin.setValue(self.config.get("batch_size", 8))
        self.batch_size_spin.setSuffix(" 个/批")
        
        self.products_per_hour_spin = QSpinBox()
        self.products_per_hour_spin.setRange(1, 30)
        self.products_per_hour_spin.setValue(self.config.get("products_per_hour", 8))
        self.products_per_hour_spin.setSuffix(" 个/小时")
        
        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(1, 10)
        self.retry_spin.setValue(5)  # 原始模块中的默认重试次数
        self.retry_spin.setSuffix(" 次")
        
        param_layout.addRow("每批数量:", self.batch_size_spin)
        param_layout.addRow("每小时上限:", self.products_per_hour_spin)
        param_layout.addRow("失败重试次数:", self.retry_spin)
        param_group.setLayout(param_layout)
        
        # 操作按钮
        btn_layout = QHBoxLayout()
        self.merge_btn = QPushButton("合并补充文件")
        self.group_btn = QPushButton("按LICENSE分组")
        self.refresh_btn = QPushButton("刷新页面")
        self.start_btn = QPushButton("开始自动上品")
        self.stop_btn = QPushButton("停止操作")
        self.stop_btn.setEnabled(False)
        
        # 绑定事件
        self.merge_btn.clicked.connect(self.merge_supplement_files)
        self.group_btn.clicked.connect(self.group_files_by_license)
        self.refresh_btn.clicked.connect(self.refresh_page)
        self.start_btn.clicked.connect(self.start_task)
        self.stop_btn.clicked.connect(self.stop_task)
        
        btn_layout.addWidget(self.merge_btn)
        btn_layout.addWidget(self.group_btn)
        btn_layout.addWidget(self.refresh_btn)
        btn_layout.addWidget(self.start_btn)
        btn_layout.addWidget(self.stop_btn)
        
        # 信息展示区
        info_group = QGroupBox("处理信息")
        info_layout = QVBoxLayout()
        self.info_text = QTextEdit()
        self.info_text.setReadOnly(True)
        info_layout.addWidget(self.info_text)
        info_group.setLayout(info_layout)
        
        # 布局组合
        layout.addWidget(folder_group)
        layout.addWidget(param_group)
        layout.addLayout(btn_layout)
        layout.addWidget(info_group)

    def browse_folder(self, line_edit, config_key):
        """浏览文件夹并更新配置"""
        folder = QFileDialog.getExistingDirectory(self, f"选择{config_key}")
        if folder:
            line_edit.setText(folder)
            old_value = self.config.get(config_key)
            self.config[config_key] = folder
            
            # 如果配置值发生变化，通知配置管理器
            if old_value != folder:
                self.main_window.config_manager.notify_config_change(
                    'ProductUploadModule', {config_key: folder}
                )

    def group_files_by_license(self):
        """按LICENSE分组（完全复用原始模块逻辑）"""
        stock_folder = self.stock_folder_edit.text()
        if not stock_folder or not os.path.exists(stock_folder):
            QMessageBox.warning(self, "路径错误", "请设置有效的库存文件夹")
            return

        self.config["stock_folder"] = stock_folder
        self.log(f"开始按LICENSE分组，库存文件夹: {stock_folder}")
        
        # 获取所有库存txt文件（排除已上传记录）
        stock_files = []
        for root, _, files in os.walk(stock_folder):
            for file in files:
                if file.endswith(".txt") and not (file.startswith("~$") or "已上传" in file):
                    stock_files.append(os.path.join(root, file))
        
        if not stock_files:
            self.log("未找到任何库存txt文件（排除已上传记录）")
            self.info_text.setText("未找到任何库存txt文件（排除已上传记录）")
            return

        # 按文件夹名分组（LICENSE组文件夹）
        license_groups = {}
        for file_path in stock_files:
            license_group = os.path.basename(os.path.dirname(file_path))
            if license_group not in license_groups:
                license_groups[license_group] = []
            license_groups[license_group].append(file_path)

        # 自然排序函数（复用原始模块）
        def natural_sort_key(name):
            import re
            parts = re.split(r'(\d+)', name)
            return [int(part) if part.isdigit() else part.lower() for part in parts]

        # 排序并显示结果
        sorted_group_names = sorted(license_groups.keys(), key=natural_sort_key)
        sorted_groups = {group: license_groups[group] for group in sorted_group_names}

        # 显示结果
        self.info_text.clear()
        total_files = 0
        for group in sorted_groups:
            count = len(sorted_groups[group])
            total_files += count
            self.info_text.append(f"LICENSE组: {group}（文件数: {count}）")
        
        self.info_text.append(f"\n总计: {len(sorted_groups)} 个组，{total_files} 个文件")
        self.log(f"按LICENSE分组完成: {len(sorted_groups)}个组，{total_files}个文件")
        
        return sorted_groups

    def merge_supplement_files(self):
        """合并补充文件（完全复用原始模块逻辑）"""
        if self.is_running:
            self.log("上一个任务尚未完成，跳过本次合并")
            return
        
        # 检查配置
        supplement_folder = self.supplement_folder_edit.text()
        stock_folder = self.stock_folder_edit.text()
        processed_folder = self.processed_folder_edit.text()
        
        if not all([supplement_folder, stock_folder, processed_folder]):
            QMessageBox.warning(self, "路径错误", "请完善所有文件夹配置")
            return

        if not os.path.exists(supplement_folder):
            self.log(f"补充文件夹不存在: {supplement_folder}")
            return

        # 更新配置
        self.config["supplement_folder"] = supplement_folder
        self.config["stock_folder"] = stock_folder
        self.config["processed_folder"] = processed_folder
        
        # 确保已处理文件夹存在
        os.makedirs(processed_folder, exist_ok=True)

        self.is_running = True
        self.update_ui_state(False)
        self.log("开始合并补充文件到库存文件")
        
        # 创建合并线程（复用原始模块逻辑）
        self.merge_thread = FileMergeThread(
            supplement_folder=supplement_folder,
            stock_folder=stock_folder,
            processed_folder=processed_folder
        )
        self.merge_thread.log_signal.connect(self.log)
        self.merge_thread.progress_signal.connect(self.progress_signal)
        self.merge_thread.finished.connect(self.on_merge_finished)
        self.merge_thread.start()

    def on_merge_finished(self):
        """文件合并完成处理"""
        self.is_running = False
        self.update_ui_state(True)
        self.log("补充文件合并流程完成")

    def refresh_page(self):
        """刷新当前网页（修复版 - 使用正确的异步资源获取方式，增加登录状态验证和重新登录支持）"""
        try:
            # 获取登录模块和登录状态
            login_module = self.main_window.module_manager.get_module("LoginModule")
            login_state = self.main_window.module_manager.get_shared_resource("login_state")
            
            # 增强的登录状态验证
            if not login_state or (login_module and not login_module.is_authenticated()):
                # 检查是否有登录模块实例，如果有则触发重新登录流程
                if login_module:
                    self.log("检测到登录状态已失效，触发重新登录流程")
                    reply = QMessageBox.question(
                        self, "登录超时", 
                        "您的登录已超时，是否重新登录？",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
                    )
                    
                    if reply == QMessageBox.Yes:
                        # 重置登录状态并触发登录
                        login_module.restart_login()
                        return
                
                # 如果用户取消重新登录或没有登录模块，显示未登录提示
                QMessageBox.warning(self, "未登录", "请先完成登录")
                return

            self.log("准备刷新网页，确保页面状态正常...")
            
            # 创建一个异步任务来刷新页面
            async def async_refresh_page():
                try:
                    # 从浏览器池管理器获取共享页面
                    from playwright_browser_manager import get_shared_page
                    page = await get_shared_page("product_uploader", "upload_page", "product_upload_module")
                    
                    if page:
                        # 刷新页面
                        await page.reload(wait_until="networkidle")
                        await page.wait_for_timeout(2000)
                        self.log("网页刷新成功")
                    else:
                        # 如果没有现成的页面，尝试通过上传器刷新
                        if hasattr(self, 'product_uploader') and self.product_uploader and hasattr(self.product_uploader, 'page') and self.product_uploader.page:
                            await self.product_uploader.page.reload(wait_until="networkidle")
                            await self.product_uploader.page.wait_for_timeout(2000)
                            self.log("通过上传器刷新页面成功")
                        else:
                            self.log("无法获取有效的页面实例进行刷新")
                            # 尝试通知用户需要重新初始化
                            QMessageBox.information(self, "提示", "刷新失败，请尝试重新启动上品任务以初始化浏览器资源")
                except Exception as e:
                    self.log(f"异步刷新页面失败: {str(e)}")
            
            # 在新的事件循环中运行异步任务
            import asyncio
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(async_refresh_page())
            loop.close()
        except Exception as e:
            self.log(f"刷新网页失败: {str(e)}")

    def start_task(self):
        """启动自动上品任务（使用Cookie认证）"""
        # 检查Playwright上传器是否初始化成功
        if not self.product_uploader:
            QMessageBox.warning(self, "初始化失败", "Playwright上传器未初始化成功，无法启动上品任务")
            return
            
        if self.is_running:
            self.log("自动上品任务已在运行中")
            return
            
        # 获取登录模块和登录状态
        login_module = self.main_window.module_manager.get_module("LoginModule")
        
        # 检查登录模块是否存在且已认证
        if not login_module or not login_module.is_authenticated():
            self.log("检测到登录状态已失效或未登录，触发重新登录流程")
            reply = QMessageBox.question(
                self, "登录超时/未登录", 
                "您的登录已超时，是否重新登录？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
            )
            
            if reply == QMessageBox.Yes:
                # 重置登录状态并触发登录
                if login_module:
                    login_module.restart_login()
                else:
                    self.log("登录模块不可用，无法自动重新登录")
                return
            
            # 如果用户取消重新登录或没有登录模块，显示未登录提示
            QMessageBox.warning(self, "未登录", "请先完成登录流程")
            self.log("未找到有效的登录状态")
            return
        
        # 获取认证信息（从模块管理器中获取Cookie和用户信息）
        cookies = None
        user_info = None
        browser = None
        context = None
        user_data_dir = None
        
        if hasattr(self.main_window, 'module_manager'):
            # 获取所有共享资源
            cookies = self.main_window.module_manager.get_shared_resource('cookies')
            user_info = self.main_window.module_manager.get_shared_resource('user_info')
            browser = self.main_window.module_manager.get_shared_resource('browser')
            context = self.main_window.module_manager.get_shared_resource('context')
            user_data_dir = self.main_window.module_manager.get_shared_resource('user_data_dir')
            
            # 打印模块管理器的当前状态，便于调试
            self.log(f"调试信息：从模块管理器获取的资源:")
            self.log(f"  - 登录状态: {self.main_window.module_manager.get_shared_resource('login_state')}")
            self.log(f"  - Cookie数量: {len(cookies) if cookies else 0}")
            self.log(f"  - 用户信息: {user_info}")
            self.log(f"  - 浏览器实例: {'已设置' if browser else '未设置'}")
            self.log(f"  - 浏览器上下文: {'已设置' if context else '未设置'}")
            self.log(f"  - 用户数据目录: {user_data_dir}")
        
        # 检查Cookie是否有效
        if not cookies:
            self.log("未获取到有效的认证Cookie")
            # 但不再阻止任务启动，因为login_backend方法会处理Cookie的获取和验证
            # 这样避免因Cookie临时缺失导致任务完全无法启动
        
        # 检查文件夹配置
        stock_folder = self.stock_folder_edit.text()
        supplement_folder = self.supplement_folder_edit.text()
        processed_folder = self.processed_folder_edit.text()
        
        if not all([stock_folder, supplement_folder, processed_folder]) or not os.path.exists(stock_folder):
            QMessageBox.warning(self, "路径错误", "请设置有效的文件夹配置")
            return
        
        # 更新配置并通知变更
        changed_config = {}
        
        batch_size = self.batch_size_spin.value()
        if batch_size != self.config.get("batch_size"):
            self.config["batch_size"] = batch_size
            changed_config["batch_size"] = batch_size
            
        products_per_hour = self.products_per_hour_spin.value()
        if products_per_hour != self.config.get("products_per_hour"):
            self.config["products_per_hour"] = products_per_hour
            changed_config["products_per_hour"] = products_per_hour
            
        # 更新文件夹配置
        self.config["stock_folder"] = stock_folder
        self.config["supplement_folder"] = supplement_folder
        self.config["processed_folder"] = processed_folder
        
        # 通知配置变更
        if changed_config:
            self.main_window.config_manager.notify_config_change(
                'ProductUploadModule', changed_config
            )
        
        self.is_running = True
        self.update_ui_state(False)
        self.log("开始自动上品任务（使用Cookie认证）")
        
        # 获取分组信息
        groups = self.group_files_by_license()
        if not groups:
            self.is_running = False
            self.update_ui_state(True)
            return
            
        # 设置上传器参数，基于Cookie认证
        uploader_config = {
            'stock_folder': stock_folder,
            'supplement_folder': supplement_folder,
            'processed_folder': processed_folder,
            'batch_size': batch_size,
            'products_per_hour': products_per_hour,
            'retry_count': self.retry_spin.value(),
            'user_info': user_info,
            'cookies': cookies,  # 关键修改：将cookies传递给上传器配置
            'browser': browser,  # 传递浏览器实例
            'context': context,  # 传递浏览器上下文
            'user_data_dir': user_data_dir  # 传递用户数据目录
        }
        
        # 创建一个专门的线程来运行异步上传任务
        class AsyncUploadThread(QThread):
            def __init__(self, uploader, groups, config):
                super().__init__()
                self.uploader = uploader
                self.groups = groups
                self.config = config
                
            def run(self):
                # 运行异步上传任务
                try:
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    loop.run_until_complete(
                        self.uploader.start_upload(
                            groups=self.groups,
                            config={
                                'stock_folder': self.config.get('stock_folder'),
                                'supplement_folder': self.config.get('supplement_folder'),
                                'processed_folder': self.config.get('processed_folder'),
                                'batch_size': self.config.get('batch_size'),
                                'products_per_hour': self.config.get('products_per_hour'),
                                'retry_count': self.config.get('retry_count'),
                                'user_info': self.config.get('user_info'),
                                'cookies': self.config.get('cookies'),  # 关键修改：将cookies传递给上传器
                                'browser': self.config.get('browser'),  # 传递浏览器实例
                                'context': self.config.get('context'),  # 传递浏览器上下文
                                'user_data_dir': self.config.get('user_data_dir')  # 传递用户数据目录
                            }
                        )
                    )
                    loop.close()
                except Exception as e:
                    if hasattr(self.uploader, 'log_signal'):
                        self.uploader.log_signal.emit(f"上传任务执行异常: {str(e)}")
                    # 发射完成信号以更新UI状态
                    if hasattr(self.uploader, 'upload_finished'):
                        self.uploader.upload_finished.emit()
        
        # 启动上传任务
        try:
            # 连接上传完成信号
            if hasattr(self.product_uploader, 'upload_finished'):
                self.product_uploader.upload_finished.connect(self.on_upload_finished)
            
            # 创建并启动线程
            self.upload_thread = AsyncUploadThread(self.product_uploader, groups, uploader_config)
            self.upload_thread.start()
        except Exception as e:
            self.log(f"启动上传任务失败: {str(e)}")
            self.is_running = False
            self.update_ui_state(True)
            
    def _async_start_upload(self, groups, config):
        """异步启动上传任务（保持兼容，不直接使用）"""
        self.log("注意：_async_start_upload方法已不再直接使用，请通过新的线程机制运行上传任务")
        # 创建并启动线程
        try:
            self.upload_thread = AsyncUploadThread(self.product_uploader, groups, config)
            self.upload_thread.start()
        except Exception as e:
            self.log(f"启动上传任务失败: {str(e)}")
            self.is_running = False
            self.update_ui_state(True)
            self.on_upload_finished()

    def on_upload_finished(self):
        """上品任务完成处理"""
        self.is_running = False
        self.update_ui_state(True)
        self.log("自动上品任务流程完成")

    def update_ui_state(self, enabled: bool):
        """更新UI状态"""
        self.merge_btn.setEnabled(enabled)
        self.group_btn.setEnabled(enabled)
        self.refresh_btn.setEnabled(enabled)
        self.start_btn.setEnabled(enabled)
        self.stop_btn.setEnabled(not enabled)
        self.stock_folder_edit.setEnabled(enabled)
        self.supplement_folder_edit.setEnabled(enabled)
        self.processed_folder_edit.setEnabled(enabled)
        self.browse_stock_btn.setEnabled(enabled)
        self.browse_supplement_btn.setEnabled(enabled)
        self.browse_processed_btn.setEnabled(enabled)
        self.batch_size_spin.setEnabled(enabled)
        self.products_per_hour_spin.setEnabled(enabled)
        self.retry_spin.setEnabled(enabled)

    def on_shared_resource_updated(self, key: str, value):
        """共享资源更新回调"""
        if key == "browser":
            self.browser = value
        elif key == "login_state":
            self.log(f"登录状态更新: {'已登录' if value else '未登录'}")

    def get_module_name(self):
        return "自动上品模块"
        
    def stop_task(self):
        """停止所有操作（支持Playwright和原有功能）"""
        super().stop_task()
        
        # 停止Playwright上传任务
        if self.product_uploader:
            try:
                # 调用上传器的停止方法
                if hasattr(self.product_uploader, 'stop_upload'):
                    # 创建一个异步任务来停止上传
                    async def stop_task_async():
                        await self.product_uploader.stop_upload()
                    
                    # 运行异步停止任务
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    loop.run_until_complete(stop_task_async())
                    loop.close()
            except Exception as e:
                self.log(f"停止Playwright上传任务时发生错误: {str(e)}")
        
        # 停止原始的上传线程（保持兼容性）
        if hasattr(self, 'upload_thread') and self.upload_thread and self.upload_thread.isRunning():
            self.upload_thread.stop()
            self.upload_thread.wait()
        
        if hasattr(self, 'merge_thread') and self.merge_thread and self.merge_thread.isRunning():
            self.merge_thread.stop()
            self.merge_thread.wait()
        
        self.is_running = False
        self.update_ui_state(True)
        self.log("操作已停止")
    
    def on_config_changed(self, module_name, changed_items):
        """处理配置变更通知"""
        # 如果是当前模块的配置变更，更新UI
        if module_name == 'ProductUploadModule':
            if 'stock_folder' in changed_items and hasattr(self, 'stock_folder_edit'):
                self.stock_folder_edit.setText(changed_items['stock_folder'])
                
            if 'supplement_folder' in changed_items and hasattr(self, 'supplement_folder_edit'):
                self.supplement_folder_edit.setText(changed_items['supplement_folder'])
                
            if 'processed_folder' in changed_items and hasattr(self, 'processed_folder_edit'):
                self.processed_folder_edit.setText(changed_items['processed_folder'])
                
            if 'batch_size' in changed_items and hasattr(self, 'batch_size_spin'):
                self.batch_size_spin.setValue(changed_items['batch_size'])
                
            if 'products_per_hour' in changed_items and hasattr(self, 'products_per_hour_spin'):
                self.products_per_hour_spin.setValue(changed_items['products_per_hour'])


# ------------------------------
# 图片翻译模块实现（严格映射原始功能）
# ------------------------------
class ImageTranslationModule(BaseModule):
    """图片翻译模块，完全对应原始图片翻译功能"""
    def __init__(self, main_window, config):
        super().__init__(main_window, config)
        self.trans_thread = None
        self.Qt = Qt  # 保存Qt引用以便在方法中使用

    def init_ui(self):
        """初始化图片翻译模块UI"""
        layout = QVBoxLayout(self)
        
        # 创建分割器
        splitter = QSplitter(Qt.Vertical)
        
        # 上部：图片选择和翻译设置
        top_widget = QWidget()
        top_layout = QHBoxLayout(top_widget)
        
        # 左侧：图片列表
        left_group = QGroupBox("待翻译图片")
        left_layout = QVBoxLayout()
        
        self.image_list = QListWidget()
        self.image_list.setAlternatingRowColors(True)
        
        # 图片操作按钮
        image_btn_layout = QHBoxLayout()
        self.btn_add_images = QPushButton("添加图片")
        self.btn_remove_image = QPushButton("移除选中")
        self.btn_clear_images = QPushButton("清空列表")
        
        image_btn_layout.addWidget(self.btn_add_images)
        image_btn_layout.addWidget(self.btn_remove_image)
        image_btn_layout.addWidget(self.btn_clear_images)
        
        left_layout.addWidget(self.image_list)
        left_layout.addLayout(image_btn_layout)
        left_group.setLayout(left_layout)
        
        # 右侧：翻译设置
        right_group = QGroupBox("翻译设置")
        right_layout = QFormLayout()
        
        # 语言选择
        self.source_lang_combo = QComboBox()
        self.target_lang_combo = QComboBox()
        
        # 语言列表（与原始翻译模块保持一致）
        lang_map = {
            "auto": "自动检测",
            "zh-CN": "中文",
            "en": "英文",
            "ja": "日文",
            "ko": "韩文",
            "fr": "法文",
            "de": "德文",
            "ru": "俄语",
            "es": "西班牙语",
            "pt": "葡萄牙语"
        }
        
        for code, name in lang_map.items():
            self.source_lang_combo.addItem(name, code)
            self.target_lang_combo.addItem(name, code)
        
        # 设置默认值
        src_idx = self.source_lang_combo.findData(self.config["image_source_lang"])
        tgt_idx = self.target_lang_combo.findData(self.config["image_target_lang"])
        if src_idx >= 0:
            self.source_lang_combo.setCurrentIndex(src_idx)
        if tgt_idx >= 0:
            self.target_lang_combo.setCurrentIndex(tgt_idx)
        
        # 输出文件夹
        self.trans_output_folder = QLineEdit(self.config["image_output_folder"])
        self.btn_choose_output = QPushButton("浏览...")
        self.btn_choose_output.clicked.connect(lambda: self.browse_folder(self.trans_output_folder, "image_output_folder"))
        
        # API设置
        self.api_key_edit = QLineEdit(self.config.get("translation_api_key", ""))
        self.api_key_edit.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        
        # 翻译选项
        self.overwrite_check = QCheckBox("覆盖已存在文件")
        self.overwrite_check.setChecked(True)
        
        self.save_original_check = QCheckBox("保留原始图片")
        
        right_layout.addRow("源语言:", self.source_lang_combo)
        right_layout.addRow("目标语言:", self.target_lang_combo)
        right_layout.addRow("输出文件夹:", self.trans_output_folder)
        right_layout.addRow("", self.btn_choose_output)
        right_layout.addRow("API密钥:", self.api_key_edit)
        right_layout.addRow("", self.overwrite_check)
        right_layout.addRow("", self.save_original_check)
        
        right_group.setLayout(right_layout)
        
        top_layout.addWidget(left_group, 3)
        top_layout.addWidget(right_group, 2)
        
        # 下部：操作按钮和状态
        bottom_widget = QWidget()
        bottom_layout = QVBoxLayout(bottom_widget)
        
        # 操作按钮
        trans_btn_layout = QHBoxLayout()
        self.btn_start_trans = QPushButton("开始翻译")
        self.btn_stop_trans = QPushButton("停止翻译")
        self.btn_stop_trans.setEnabled(False)
        
        trans_btn_layout.addWidget(self.btn_start_trans)
        trans_btn_layout.addWidget(self.btn_stop_trans)
        
        # 状态信息
        self.trans_info = QTextEdit()
        self.trans_info.setReadOnly(True)
        self.trans_info.setPlaceholderText("翻译进度将显示在这里...")
        
        bottom_layout.addLayout(trans_btn_layout)
        bottom_layout.addWidget(QLabel("翻译状态:"))
        bottom_layout.addWidget(self.trans_info)
        
        # 添加到分割器
        splitter.addWidget(top_widget)
        splitter.addWidget(bottom_widget)
        splitter.setSizes([400, 200])
        
        layout.addWidget(splitter)
        
        # 绑定事件
        self.btn_add_images.clicked.connect(self.add_images)
        self.btn_remove_image.clicked.connect(self.remove_image)
        self.btn_clear_images.clicked.connect(self.clear_images)
        self.btn_start_trans.clicked.connect(self.start_task)
        self.btn_stop_trans.clicked.connect(self.stop_task)

    def browse_folder(self, line_edit, config_key):
        """浏览文件夹并更新配置"""
        folder = QFileDialog.getExistingDirectory(self, f"选择{config_key}")
        if folder:
            line_edit.setText(folder)
            self.config[config_key] = folder

    def add_images(self):
        """添加图片到列表（与原始模块一致）"""
        default_dir = self.config["image_output_folder"]
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择图片文件", default_dir, 
            "图片文件 (*.png *.jpg *.jpeg *.bmp *.gif)"
        )
        
        if files:
            added = 0
            for file in files:
                # 检查是否已在列表中
                exists = False
                for i in range(self.image_list.count()):
                    if self.image_list.item(i).data(Qt.UserRole) == file:
                        exists = True
                        break
                if not exists:
                    item = QListWidgetItem(os.path.basename(file))
                    item.setData(Qt.UserRole, file)  # 存储完整路径
                    self.image_list.addItem(item)
                    added += 1
            self.log(f"已添加 {added} 张图片")

    def remove_image(self):
        """移除选中的图片"""
        selected = self.image_list.selectedItems()
        if not selected:
            QMessageBox.warning(self, "提示", "请先选择要移除的图片")
            return
            
        count = len(selected)
        for item in selected:
            self.image_list.takeItem(self.image_list.row(item))
        self.log(f"已移除 {count} 张图片")

    def clear_images(self):
        """清空图片列表"""
        if self.image_list.count() > 0:
            reply = QMessageBox.question(
                self, "确认", "确定要清空所有图片吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                self.image_list.clear()
                self.log("已清空图片列表")

    def start_task(self):
        """启动图片翻译任务（严格对应原始模块流程）"""
        if self.is_running:
            self.log("翻译任务已在运行中")
            return
            
        # 检查图片列表
        if self.image_list.count() == 0:
            QMessageBox.warning(self, "提示", "请先添加图片")
            return
            
        # 检查输出文件夹
        output_folder = self.trans_output_folder.text()
        if not output_folder:
            QMessageBox.warning(self, "提示", "请选择输出文件夹")
            return
            
        # 更新配置
        self.config["translation_api_key"] = self.api_key_edit.text()
        self.config["image_source_lang"] = self.source_lang_combo.currentData()
        self.config["image_target_lang"] = self.target_lang_combo.currentData()
        self.config["image_output_folder"] = output_folder
        
        # 确保输出文件夹存在
        os.makedirs(output_folder, exist_ok=True)
        
        # 收集图片列表
        image_files = []
        for i in range(self.image_list.count()):
            image_files.append(self.image_list.item(i).data(self.Qt.UserRole))
        
        self.is_running = True
        self.update_ui_state(False)
        self.trans_info.clear()
        self.log(f"开始翻译 {len(image_files)} 张图片")
        
        # 创建翻译线程（复用原始模块逻辑）
        self.trans_thread = ImageTranslationThread(
            image_files=image_files,
            output_folder=output_folder,
            src_lang=self.config["image_source_lang"],
            dest_lang=self.config["image_target_lang"],
            api_key=self.config["translation_api_key"],
            config=self.config,
            overwrite=self.overwrite_check.isChecked(),
            save_original=self.save_original_check.isChecked()
        )
        
        # 使用Qt.DirectConnection替代默认连接，避免隐式的QTextCursor传递
        from PyQt5.QtCore import Qt
        self.trans_thread.log_signal.connect(self.log, Qt.DirectConnection)
        # 使用lambda函数将字符串转换为只包含基本类型的信号
        self.trans_thread.status_signal.connect(lambda text: self.update_trans_info(text))
        self.trans_thread.progress_signal.connect(lambda value, desc: self.progress_signal.emit(value, desc))
        self.trans_thread.finished.connect(self.on_trans_finished)
        self.trans_thread.start()

    def on_trans_finished(self):
        """翻译任务完成处理"""
        self.is_running = False
        self.update_ui_state(True)
        self.log("图片翻译任务完成")
        
    def update_trans_info(self, text):
        """安全更新翻译状态信息（确保在主线程中执行）"""
        if self.trans_info and hasattr(self.trans_info, 'append'):
            # 使用UiUpdateHelper类来确保线程安全地更新UI
            from PyQt5.QtCore import QObject, pyqtSignal
            
            # 定义一个临时的辅助类用于线程安全更新
            class TransInfoUpdateHelper(QObject):
                update_signal = pyqtSignal(str)
                
                def __init__(self, text_edit):
                    super().__init__()
                    self.text_edit = text_edit
                    self.update_signal.connect(self._update_ui)
                    
                def _update_ui(self, text):
                    if self.text_edit and hasattr(self.text_edit, 'append'):
                        self.text_edit.append(str(text))
                        if hasattr(self.text_edit, 'ensureCursorVisible'):
                            self.text_edit.ensureCursorVisible()
            
            # 创建辅助对象并发送更新信号
            helper = TransInfoUpdateHelper(self.trans_info)
            helper.update_signal.emit(str(text))

    def update_ui_state(self, enabled: bool):
        """更新UI状态"""
        self.btn_add_images.setEnabled(enabled)
        self.btn_remove_image.setEnabled(enabled)
        self.btn_clear_images.setEnabled(enabled)
        self.btn_start_trans.setEnabled(enabled)
        self.btn_stop_trans.setEnabled(not enabled)
        self.source_lang_combo.setEnabled(enabled)
        self.target_lang_combo.setEnabled(enabled)
        self.trans_output_folder.setEnabled(enabled)
        self.btn_choose_output.setEnabled(enabled)
        self.api_key_edit.setEnabled(enabled)
        self.overwrite_check.setEnabled(enabled)
        self.save_original_check.setEnabled(enabled)

    def get_module_name(self):
        return "图片翻译模块"


# ------------------------------
# 线程类实现（复用原始模块核心逻辑）
# ------------------------------
class LoginThread(QThread):
    """登录线程，完全复用原始登录模块的核心逻辑"""
    log_signal = pyqtSignal(str)
    login_success = pyqtSignal(object)  # 传递浏览器实例

    def __init__(self, username, password, config, auto_login=True, timeout=900):
        super().__init__()
        self.username = username
        self.password = password
        self.config = config
        self.auto_login = auto_login  # True:自动登录, False:手动登录
        self.timeout = timeout
        self.browser = None
        self.temp_profile_dir = None
        self.is_running = True

    def run(self):
        try:
            from selenium import webdriver
            from selenium.webdriver.edge.options import Options
            from selenium.webdriver.edge.service import Service
            from selenium.webdriver.common.by import By
            from selenium.webdriver.support.ui import WebDriverWait
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.common.exceptions import TimeoutException, NoSuchElementException

            # 初始化浏览器配置（复用原始模块）
            options = Options()
            
            # 性能优化配置
            options.add_argument("--disable-extensions")
            options.add_argument("--disable-plugins-discovery")
            options.add_argument("--disable-component-update")
            options.add_argument("--disable-background-networking")
            options.add_argument("--no-first-run")
            options.add_argument("--no-default-browser-check")
            options.add_argument("--low-memory")
            options.add_argument("--disable-features=TranslateUI")
            options.add_argument("--disable-print-preview")
            options.add_argument("--disable-notifications")
            
            # 基础配置
            options.add_argument("--disable-gpu")
            options.add_argument("--no-sandbox")
            options.add_argument("--disable-dev-shm-usage")
            options.add_argument("--disable-blink-features=AutomationControlled")
            options.add_argument("--start-maximized")
            
            # 无头模式配置
            if self.config["headless_mode"]:
                options.add_argument("--headless=new")
                options.add_argument("--window-size=1920,1080")
                options.add_argument("--force-renderer-accessibility")
            
            # 远程调试
            options.add_argument("--remote-debugging-port=9222")
            options.add_argument("--remote-debugging-address=0.0.0.0")
            
            # 浏览器指纹（复用原始模块）
            options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0")
            
            # 禁用自动化特征
            options.add_experimental_option("excludeSwitches", ["enable-automation"])
            options.add_experimental_option("useAutomationExtension", False)
            
            # 临时用户目录
            self.temp_profile_dir = tempfile.mkdtemp(prefix="edge_profile_")
            options.add_argument(f"--user-data-dir={self.temp_profile_dir}")
            
            # 初始化浏览器
            service = Service(
                self.config["driver_path"],
                log_path=os.devnull,
                service_args=["--silent"]
            )
            
            self.browser = webdriver.Edge(service=service, options=options)
            
            # 注入防检测脚本（复用原始模块）
            self.browser.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
                "source": """
                    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                    Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh'] });
                """
            })
            
            self.log_signal.emit("浏览器初始化完成")
            
            # 加载登录页面
            self.browser.get(self.config["login_url"])
            WebDriverWait(self.browser, 10).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            self._human_delay(1, 2)
            
            if self.auto_login:
                # 执行自动登录（复用原始模块逻辑）
                self._perform_auto_login()
            else:
                # 执行手动登录（复用原始模块逻辑）
                self._perform_manual_login()
                
        except Exception as e:
            self.log_signal.emit(f"登录失败: {str(e)}")
            if self.browser:
                self.browser.quit()
            self._cleanup_temp_files()

    def _perform_auto_login(self):
        """自动登录流程（复用原始模块）"""
        try:
            from selenium.webdriver.common.by import By
            from selenium.webdriver.support.ui import WebDriverWait
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.common.exceptions import TimeoutException, NoSuchElementException

            # 输入用户名
            username_element = self._get_element_with_retry(By.XPATH, self.config["xpaths"]["login_username"])
            self.log_signal.emit("找到用户名输入框")
            self.browser.execute_script("arguments[0].focus();", username_element)
            self._human_delay()
            if not self._safe_input(username_element, self.username):
                raise Exception("用户名输入失败")
                
            # 输入密码
            password_element = self._get_element_with_retry(By.XPATH, self.config["xpaths"]["login_password"])
            self.log_signal.emit("找到密码输入框")
            self.browser.execute_script("arguments[0].focus();", password_element)
            self._human_delay()
            if not self._safe_input(password_element, self.password):
                raise Exception("密码输入失败")
            
            # 检查是否有验证码（原始模块逻辑）
            try:
                verify_element = self.browser.find_element(By.XPATH, self.config["xpaths"]["login_verify_code"])
                self.log_signal.emit("检测到验证码，需要手动输入")
                self._wait_for_manual_verification()
            except NoSuchElementException:
                self.log_signal.emit("未检测到验证码，直接登录")
                
            # 点击登录按钮
            login_button = self._get_element_with_retry(By.XPATH, self.config["xpaths"]["login_button"])
            login_button.click()
            self._human_delay(2, 3)
            
            # 验证登录结果
            self._verify_login_success()
            
        except Exception as e:
            raise Exception(f"自动登录流程失败: {str(e)}")

    def _perform_manual_login(self):
        """手动登录流程（复用原始模块）"""
        self.log_signal.emit("\n===== 请手动完成登录 =====")
        self.log_signal.emit("1. 打开浏览器访问: http://localhost:9222")
        self.log_signal.emit("2. 选择登录页面的标签")
        self.log_signal.emit("3. 手动输入验证码并点击登录按钮")
        self.log_signal.emit("=========================\n")
        
        # 等待登录完成
        self._wait_for_manual_verification()
        self._verify_login_success()

    def _verify_login_success(self):
        """验证登录是否成功（复用原始模块）"""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.common.exceptions import TimeoutException

        try:
            # 等待登录成功标识
            WebDriverWait(self.browser, 30).until(
                EC.presence_of_element_located((By.XPATH, self.config["xpaths"]["login_success_indicator"]))
            )
            self.log_signal.emit("登录成功！")
            self.login_success.emit(self.browser)
        except TimeoutException:
            raise Exception("登录验证失败，未找到登录成功标识")

    def _wait_for_manual_verification(self):
        """等待手动验证（复用原始模块）"""
        from selenium.webdriver.common.by import By
        from selenium.common.exceptions import NoSuchElementException

        start_time = time.time()
        check_interval = 5
        
        while time.time() - start_time < self.timeout and self.is_running:
            elapsed = time.time() - start_time
            remaining = self.timeout - elapsed
            self.log_signal.emit(f"等待手动操作... 剩余时间: {int(remaining//60)}分{int(remaining%60)}秒")
            
            # 检查是否已登录成功
            try:
                self.browser.find_element(By.XPATH, self.config["xpaths"]["login_success_indicator"])
                self.log_signal.emit("检测到已登录成功")
                return
            except NoSuchElementException:
                pass
                
            time.sleep(check_interval)
            
        if not self.is_running:
            raise Exception("用户终止了登录流程")
        else:
            raise Exception(f"登录超时（超过{self.timeout//60}分钟）")

    def _get_element_with_retry(self, by, value, max_retries=3, timeout=10):
        """带重试的元素查找（复用原始模块）"""
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.common.exceptions import TimeoutException

        for attempt in range(max_retries):
            try:
                element = WebDriverWait(self.browser, timeout).until(
                    EC.element_to_be_clickable((by, value))
                )
                self.browser.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
                self._human_delay(0.3, 0.7)
                return element
            except TimeoutException:
                if attempt < max_retries - 1:
                    self.log_signal.emit(f"元素定位重试 ({attempt + 1}/{max_retries}) - {value}")
                    time.sleep(1)
                else:
                    raise Exception(f"元素定位失败 - {value}")

    def _safe_input(self, element, text):
        """安全输入文本（复用原始模块的防检测输入）"""
        try:
            self.browser.execute_script("arguments[0].value = '';", element)
            self._human_delay()
            
            # 模拟人类输入速度
            for char in text:
                self.browser.execute_script(
                    "arguments[0].value += arguments[1];", 
                    element, 
                    char
                )
                self.browser.execute_script("""
                    var event = new Event('input', { bubbles: true });
                    arguments[0].dispatchEvent(event);
                """, element)
                self._human_delay(0.03, 0.15)
                
            self.browser.execute_script("""
                var event = new Event('change', { bubbles: true });
                arguments[0].dispatchEvent(event);
            """, element)
            return True
        except Exception as e:
            self.log_signal.emit(f"输入失败: {str(e)}")
            return False

    def _human_delay(self, min_sec=0.2, max_sec=0.5):
        """模拟人类操作延迟（复用原始模块）"""
        time.sleep(random.uniform(min_sec, max_sec))

    def _cleanup_temp_files(self):
        """清理临时文件（复用原始模块）"""
        if self.temp_profile_dir and os.path.exists(self.temp_profile_dir):
            try:
                shutil.rmtree(self.temp_profile_dir, ignore_errors=True)
                self.log_signal.emit("临时文件已清理")
            except Exception as e:
                self.log_signal.emit(f"清理临时文件失败: {str(e)}")

    def stop(self):
        """停止线程"""
        self.is_running = False


class FileMergeThread(QThread):
    """文件合并线程，复用原始模块的合并逻辑"""
    log_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int, str)

    def __init__(self, supplement_folder, stock_folder, processed_folder):
        super().__init__()
        self.supplement_folder = supplement_folder
        self.stock_folder = stock_folder
        self.processed_folder = processed_folder
        self.is_running = True

    def run(self):
        try:
            # 获取所有执照文件夹（复用原始模块逻辑）
            license_folders = [
                f for f in os.listdir(self.stock_folder)
                if os.path.isdir(os.path.join(self.stock_folder, f))
            ]
            if not license_folders:
                self.log_signal.emit("商品库存文件夹下无执照子文件夹，无法合并补充文件")
                return

            # 获取所有补充文件（复用原始模块逻辑）
            supplement_files = [
                f for f in os.listdir(self.supplement_folder)
                if f.endswith(".txt") and not f.startswith("~$")
            ]
            
            if not supplement_files:
                self.log_signal.emit("补充文件夹中未找到任何txt文件")
                return
                
            total_files = len(supplement_files)
            self.log_signal.emit(f"发现{total_files}个补充文件，开始处理...")

            # 处理每个补充文件（复用原始模块的合并逻辑）
            for i, filename in enumerate(supplement_files, 1):
                if not self.is_running:
                    break
                    
                progress = int(i / total_files * 100)
                self.progress_signal.emit(progress, f"处理文件 {i}/{total_files}")
                
                supplement_path = os.path.join(self.supplement_folder, filename)
                self.log_signal.emit(f"处理补充文件: {filename}")

                # 匹配对应的执照文件夹（复用原始模块逻辑）
                license_match = self._find_matching_license(filename, license_folders)
                if not license_match:
                    self.log_signal.emit(f"未找到匹配的执照文件夹，跳过文件: {filename}")
                    continue

                # 合并文件（复用原始模块的核心合并逻辑）
                self._merge_files(supplement_path, license_match)
                
                # 移动到已处理文件夹（复用原始模块）
                dest_path = os.path.join(self.processed_folder, filename)
                if os.path.exists(dest_path):
                    name, ext = os.path.splitext(filename)
                    dest_path = os.path.join(self.processed_folder, f"{name}_{datetime.now().strftime('%Y%m%d%H%M%S')}{ext}")
                
                shutil.move(supplement_path, dest_path)
                self.log_signal.emit(f"文件已处理并移动: {dest_path}")

            self.progress_signal.emit(100, "文件合并完成")
            
        except Exception as e:
            self.log_signal.emit(f"文件合并失败: {str(e)}")

    def _find_matching_license(self, filename, license_folders):
        """查找匹配的执照文件夹（复用原始模块逻辑）"""
        # 这里实现原始模块中的匹配逻辑
        # 例如：从文件名提取关键字与执照文件夹名匹配
        import re
        
        # 提取文件名中的数字部分作为匹配关键字
        match = re.search(r'\d+', filename)
        if not match:
            return None
            
        keyword = match.group()
        
        # 查找包含该关键字的执照文件夹
        for folder in license_folders:
            if keyword in folder:
                return os.path.join(self.stock_folder, folder)
                
        return None

    def _merge_files(self, supplement_path, license_folder):
        """合并补充文件到库存文件（复用原始模块逻辑）"""
        # 实现原始模块中的文件合并逻辑
        # 1. 读取补充文件内容
        # 2. 找到对应的库存文件
        # 3. 合并内容并保存
        
        # 这里仅为示例，实际应替换为原始模块的合并代码
        with open(supplement_path, "r", encoding="utf-8", errors="ignore") as f:
            supplement_content = f.read()
            
        # 查找对应的库存文件（示例逻辑）
        stock_files = [f for f in os.listdir(license_folder) if f.endswith(".txt")]
        if not stock_files:
            self.log_signal.emit(f"执照文件夹中未找到库存文件: {license_folder}")
            return
            
        # 合并到第一个库存文件（示例）
        stock_path = os.path.join(license_folder, stock_files[0])
        with open(stock_path, "a", encoding="utf-8") as f:
            f.write("\n\n===== 补充内容 =====")
            f.write(supplement_content)
            
        self.log_signal.emit(f"已合并到库存文件: {stock_path}")

    def stop(self):
        """停止线程"""
        self.is_running = False


class ProductUploadThread(QThread):
    """自动上品线程，复用原始模块的上品逻辑"""
    log_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int, str)

    def __init__(self, browser, config, groups, retry_count=5):
        super().__init__()
        self.browser = browser
        self.config = config
        self.groups = groups
        self.retry_count = retry_count
        self.is_running = True
        # 初始化上传计数
        self.shop_upload_counts = {}
        self.products_per_shop_per_hour = config.get('products_per_shop_per_hour', 5)

    def run(self):
        try:
            from selenium.webdriver.common.by import By
            from selenium.webdriver.support.ui import WebDriverWait
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.common.exceptions import TimeoutException, NoSuchElementException, WebDriverException
            from collections import defaultdict
            import os
            import time

            # 导航到上传页面（复用原始模块逻辑）
            self.log_signal.emit("导航到商品上传页面")
            self.browser.get(self.config["backend_url"])
            time.sleep(2)
            
            # 初始化店铺上传统计
            self.shop_upload_counts = defaultdict(int)
            
            # 处理每个LICENSE组
            total_groups = len(self.groups)
            group_index = 0
            total_uploaded = 0
            
            for group_name, files in self.groups.items():
                if not self.is_running:
                    break
                    
                group_index += 1
                progress = int((group_index - 1) / total_groups * 100)
                self.progress_signal.emit(progress, f"处理LICENSE组 {group_name} ({group_index}/{total_groups})")
                
                self.log_signal.emit(f"\n" + "="*60)
                self.log_signal.emit(f"📌 开始处理执照组: {group_name}")
                self.log_signal.emit(f"📁 该组包含 {len(files)} 个文件")
                self.log_signal.emit("="*60)
                
                # 处理组内每个文件
                for file_idx, stock_path in enumerate(files, 1):
                    if not self.is_running:
                        break
                         
                    # 读取当前文件的SKU
                    file_name = os.path.basename(stock_path)
                    self.log_signal.emit(f"\n📄 处理文件 {file_idx}/{len(files)}: {file_name}（计划上传{self.products_per_shop_per_hour}个）")
                    all_skus = self._read_skus_from_file(stock_path)
                    if not all_skus:
                        self.log_signal.emit(f"⚠️ 文件'{file_name}'无有效SKU，跳过")
                        continue

                    # 为每个文件执行上传
                    try:
                        # 1. 进入上传页面（点击两次上传按钮）
                        self.browser.switch_to.default_content()
                        if not self._safe_click(By.XPATH, self.config["xpaths"]["upload_button_first"]):
                            raise Exception("无法点击第一个上传按钮")
                        time.sleep(2)
                        if not self._safe_click(By.XPATH, self.config["xpaths"]["upload_button_second"]):
                            raise Exception("无法点击第二个上传按钮")
                        time.sleep(3)  # 等待页面加载

                        # 2. 切换到外层iframe
                        if not self._switch_to_iframe(self.config["xpaths"]["target_iframe"]):
                            raise Exception("无法切换到外层iframe")

                        # 3. 点击添加按钮
                        if not self._safe_click(By.XPATH, self.config["xpaths"]["add_button"]):
                            raise Exception("无法点击添加按钮")
                        time.sleep(self.config["popup_load_delay"])

                        # 4. 切换到内层iframe（弹窗）
                        if not self._switch_to_iframe(
                            self.config["xpaths"]["inner_iframe_xpath"],
                            switch_to_default_first=False
                        ):
                            raise Exception("无法切换到内层弹窗iframe")

                        # 5. 选择店铺并上传
                        self._select_shop_and_upload(file_name, all_skus, group_name, stock_path)

                    except Exception as e:
                        self.log_signal.emit(f"⚠️ 文件'{file_name}'处理异常: {str(e)}")
                        try:
                            self.browser.switch_to.default_content()
                        except:
                            pass
                        continue

            self.progress_signal.emit(100, "所有商品上传完成")
            self.log_signal.emit(f"\n{'-'*80}")
            self.log_signal.emit(f"批量上传任务完成，本批次共上传 {total_uploaded} 个商品")
            self.log_signal.emit("="*80)
            
        except Exception as e:
            self.log_signal.emit(f"自动上品失败: {str(e)}")

    def _select_shop_and_upload(self, file_name, all_skus, group_name, stock_path):
        """选择店铺并执行上传"""
        from selenium.webdriver.support.ui import Select
        import os
        import time

        try:
            # 读取店铺限额信息
            shop_quota = self._read_shop_quota()
                
            shop_select = WebDriverWait(self.browser, 15).until(
                EC.presence_of_element_located((By.XPATH, self.config["xpaths"]["shop_select"]))
            )
            select = Select(shop_select)
            shop_keyword = os.path.splitext(file_name)[0]
            # 精确匹配执照部分（分割'-'前的文本）
            license_name = shop_keyword.split('-')[0] if '-' in shop_keyword else shop_keyword
            self.log_signal.emit(f"🔍 正在查找执照组 '{license_name}' 下的所有店铺...")
            
            # 收集所有匹配的店铺 - 修改匹配规则为包含执照组关键词
            matched_shops = []
            for option in select.options:
                option_text = option.text.strip()
                # 匹配规则：选项文本包含执照组关键词
                if license_name in option_text:
                    matched_shops.append({
                        'text': option_text,
                        'value': option.get_attribute("value") or option_text
                    })
            
            if not matched_shops:
                # 未匹配到则选择第一个店铺
                select.select_by_index(0)
                selected_shop = {
                    'text': select.first_selected_option.text.strip(),
                    'value': select.first_selected_option.get_attribute("value") or select.first_selected_option.text.strip()
                }
                matched_shops = [selected_shop]
                self.log_signal.emit(f"⚠️ 未找到匹配店铺，选择默认第一个: {selected_shop['text']} (ID: {selected_shop['value']})")
            else:
                self.log_signal.emit(f"✅ 找到 {len(matched_shops)} 家匹配店铺")
            
            # 保存当前执照组的原始SKU列表，用于所有店铺
            original_all_skus = all_skus.copy()
            
            # 遍历所有匹配店铺上传
            for shop in matched_shops:
                if not self.is_running:
                    break
                     
                # 实时读取源文件获取最新SKU列表
                all_skus = self._read_skus_from_file(stock_path)
                
                shop_id = shop['value']
                shop_name = shop['text']
                
                # 检查店铺每小时上传限制
                if shop_id not in self.shop_upload_counts:
                    self.shop_upload_counts[shop_id] = 0
                remaining_quota = self.products_per_shop_per_hour - self.shop_upload_counts[shop_id]
                if remaining_quota <= 0:
                    self.log_signal.emit(f"⚠️ 店铺 {shop_name} 已达每小时上传上限({self.products_per_shop_per_hour}个)，跳过")
                    continue
                
                # 检查店铺限额文件中的剩余可上传数量
                if shop_quota:
                    # 模糊匹配店铺名（按名称长度倒序，确保最长匹配优先）
                    matching_shop = None
                    # 按店铺名长度倒序排序，避免短名称优先匹配
                    sorted_quota_shops = sorted(shop_quota.keys(), key=lambda x: len(x), reverse=True)
                    for quota_shop in sorted_quota_shops:
                        if quota_shop in shop_name:
                            matching_shop = quota_shop
                            break
                    if matching_shop:
                        shop_remaining_quota = shop_quota[matching_shop]
                        self.log_signal.emit(f"🎯 店铺 '{shop_name}' 匹配限额记录 '{matching_shop}'，剩余可上传数量: {shop_remaining_quota}")
                        if shop_remaining_quota <= 0:
                            self.log_signal.emit(f"❌ 店铺 '{shop_name}' 剩余可上传数量为 0，跳过上传")
                            continue
                
                # 为当前店铺分配不重复的SKU
                # 读取当前店铺的已上传记录（使用店铺名作为标识）
                shop_specific_uploaded_file = os.path.join(
                    self.config["uploaded_sku_folder"], 
                    f"{license_name}_{shop_name.replace('/', '_')}_已上传.txt"
                )
                
                # 获取该店铺已上传的SKU
                shop_uploaded_skus = []
                if os.path.exists(shop_specific_uploaded_file):
                    try:
                        with open(shop_specific_uploaded_file, "r", encoding="utf-8", errors="ignore") as f:
                            shop_uploaded_skus = [line.strip() for line in f if line.strip()]
                    except Exception as e:
                        self.log_signal.emit(f"读取店铺{shop_name}已上传SKU失败: {str(e)}")
                
                # 从原始SKU列表中选择未上传过的SKU
                to_upload_for_shop = [sku for sku in original_all_skus if sku not in shop_uploaded_skus][:self.products_per_shop_per_hour]
                
                if not to_upload_for_shop:
                    self.log_signal.emit(f"⚠️ 店铺{shop_name}无新SKU可上传，跳过")
                    continue
                
                self.log_signal.emit(f"📦 为店铺{shop_name}分配{len(to_upload_for_shop)}个SKU")
                
                # 执行上传
                self._perform_upload(shop, to_upload_for_shop, shop_specific_uploaded_file, stock_path)

        except Exception as e:
            self.log_signal.emit(f"⚠️ 店铺选择失败: {str(e)}")

    def _perform_upload(self, shop, to_upload_for_shop, shop_specific_uploaded_file, stock_path):
        """执行具体的上传操作"""
        from selenium.webdriver.support.ui import Select
        import time

        shop_id = shop['value']
        shop_name = shop['text']
        selected_shop_id = None
        
        try:
            # 重新获取店铺选择器（防止元素过时）
            shop_select = WebDriverWait(self.browser, 15).until(
                EC.presence_of_element_located((By.XPATH, self.config["xpaths"]["shop_select"]))
            )
            select = Select(shop_select)
            select.select_by_visible_text(shop_name)
            selected_shop_id = shop_id
            self.log_signal.emit(f"✅ 选择店铺: {shop_name} (ID: {selected_shop_id}) - 准备上传{len(to_upload_for_shop)}个SKU")
        except Exception as e:
            self.log_signal.emit(f"⚠️ 切换店铺 {shop_name} 失败: {str(e)}")
            return
        
        # 6. 输入SKU（分步骤输入）- 增加重试和错误处理
        try:
            # 增加重试机制
            sku_input_success = False
            for sku_input_retry in range(self.retry_count):
                try:
                    sku_input = WebDriverWait(self.browser, 15).until(
                        EC.presence_of_element_located((By.XPATH, self.config["xpaths"]["product_id"]))
                    )
                    # 确保输入框可交互
                    WebDriverWait(self.browser, 10).until(
                        EC.element_to_be_clickable((By.XPATH, self.config["xpaths"]["product_id"]))
                    )
                    sku_input.clear()
                    time.sleep(1)
                    
                    # 使用JavaScript设置value属性作为备选
                    all_skus_text = "\n".join(to_upload_for_shop)
                    self.browser.execute_script("arguments[0].value = arguments[1];", sku_input, all_skus_text)
                    
                    # 触发输入事件，确保页面能识别输入
                    self.browser.execute_script("""
                        var event = new Event('input', { bubbles: true });
                        arguments[0].dispatchEvent(event);
                        var changeEvent = new Event('change', { bubbles: true });
                        arguments[0].dispatchEvent(changeEvent);
                    """, sku_input)
                    
                    self.log_signal.emit(f"✅ 完成SKU输入（尝试{sku_input_retry+1}）")
                    sku_input_success = True
                    break
                except Exception as e:
                    self.log_signal.emit(f"⚠️ SKU输入尝试 {sku_input_retry+1} 失败: {str(e)}")
                    if sku_input_retry < self.retry_count - 1:
                        time.sleep(2)  # 等待后重试
            
            if not sku_input_success:
                raise Exception("所有SKU输入尝试均失败")
        except Exception as e:
            self.log_signal.emit(f"⚠️ SKU输入失败: {str(e)}")
            return
        
        # 7. 点击提交按钮
        if not self._safe_click(By.XPATH, self.config["xpaths"]["submit_button_icon"]):
            self.log_signal.emit("⚠️ 无法点击提交按钮，尝试下一家店铺")
            return
        
        self.log_signal.emit("✅ 提交按钮点击成功，等待上传结果...")
        
        # 获取上传前表格状态
        initial_table_state = self._get_table_state()
        
        # 8. 检测上传结果
        upload_success = False
        try:
            upload_success = self._detect_success_via_script(
                expected_store_id=selected_shop_id,
                initial_table_state=initial_table_state
            )
        except Exception as e:
            self.log_signal.emit(f"检测过程异常: {str(e)}")
        
        # 9. 处理上传结果
        if upload_success:
            self.log_signal.emit(f"🎉 店铺{shop_name}批量上传成功！已上传 {len(to_upload_for_shop)} 个SKU")
            
            # 保存已上传记录（使用店铺特定的文件）
            if self._save_uploaded_skus(shop_specific_uploaded_file, to_upload_for_shop):
                # 从源文件移除已上传SKU
                self._remove_uploaded_skus_from_source(stock_path, to_upload_for_shop)
                self.shop_upload_counts[shop_id] += len(to_upload_for_shop)
                
                # 更新店铺限额文件
                shop_quota = self._read_shop_quota()
                if shop_name in shop_quota:
                    self._update_shop_quota(shop_name, len(to_upload_for_shop))
            else:
                self.log_signal.emit("⚠️ 上传成功但保存记录失败，可能导致重复上传")
            
            # 上传成功后弹窗消失，立即点击添加按钮开始下一次上传
            try:
                # 确保切换到正确的上下文
                self.browser.switch_to.default_content()
                self._switch_to_iframe(self.config["xpaths"]["target_iframe"])
                # 点击添加按钮
                if self._safe_click(By.XPATH, self.config["xpaths"]["add_button"]):
                    self.log_signal.emit("✅ 上传成功后自动点击添加按钮，准备下一次上传")
                else:
                    self.log_signal.emit("⚠️ 上传成功后点击添加按钮失败，将在下一个店铺处理时重试")
            except Exception as e:
                self.log_signal.emit(f"⚠️ 上传成功后点击添加按钮异常: {str(e)}")
            
            # 为下一个店铺重新进入iframe
            try:
                self._switch_to_iframe(self.config["xpaths"]["inner_iframe_xpath"], switch_to_default_first=False)
            except:
                pass
        else:
            self.log_signal.emit("❌ 上传失败或未检测到成功状态")
            # 仅失败时关闭弹窗
            try:
                self.browser.switch_to.default_content()
                self._switch_to_iframe(self.config["xpaths"]["target_iframe"])
                if self._safe_click(By.XPATH, self.config["xpaths"]["add_button"]):
                    self.log_signal.emit("✅ 上传失败后重新点击添加按钮")
                # 为下一个店铺重新进入iframe
                try:
                    self._switch_to_iframe(self.config["xpaths"]["inner_iframe_xpath"], switch_to_default_first=False)
                except:
                    pass
            except Exception as e:
                self.log_signal.emit(f"⚠️ 上传失败后处理异常: {str(e)}")

    def _safe_click(self, by, value, max_retries=3):
        """安全点击元素，带重试机制"""
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
        import time

        for attempt in range(max_retries):
            try:
                element = WebDriverWait(self.browser, 10).until(
                    EC.element_to_be_clickable((by, value))
                )
                element.click()
                return True
            except Exception as e:
                if attempt < max_retries - 1:
                    time.sleep(1)
                else:
                    self.log_signal.emit(f"点击元素失败 {value}: {str(e)}")
        return False

    def _switch_to_iframe(self, xpath, switch_to_default_first=True):
        """切换到指定的iframe"""
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
        import time

        try:
            if switch_to_default_first:
                self.browser.switch_to.default_content()
            iframe = WebDriverWait(self.browser, 15).until(
                EC.presence_of_element_located((By.XPATH, xpath))
            )
            self.browser.switch_to.frame(iframe)
            return True
        except Exception as e:
            self.log_signal.emit(f"切换到iframe失败 {xpath}: {str(e)}")
            return False

    def _read_skus_from_file(self, file_path):
        """从文件中读取SKU列表"""
        import os
        
        skus = []
        try:
            if os.path.exists(file_path):
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        stripped = line.strip()
                        if stripped and not stripped.startswith('#'):
                            skus.append(stripped)
        except Exception as e:
            self.log_signal.emit(f"读取SKU文件失败 {file_path}: {str(e)}")
        return skus

    def _save_uploaded_skus(self, file_path, skus):
        """保存已上传的SKU列表"""
        import os
        import time
        
        try:
            # 确保文件夹存在
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            # 读取已有内容
            existing_skus = set()
            if os.path.exists(file_path):
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    existing_skus = set(line.strip() for line in f if line.strip())
            # 添加新SKU
            existing_skus.update(skus)
            # 保存回文件
            with open(file_path, "w", encoding="utf-8") as f:
                f.write("\n".join(sorted(existing_skus)))
            return True
        except Exception as e:
            self.log_signal.emit(f"保存已上传SKU失败 {file_path}: {str(e)}")
            return False

    def _remove_uploaded_skus_from_source(self, source_path, uploaded_skus):
        """从源文件中移除已上传的SKU"""
        import os
        
        try:
            if os.path.exists(source_path):
                with open(source_path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
                
            # 过滤掉已上传的SKU
            remaining_lines = []
            for line in lines:
                stripped = line.strip()
                if stripped and not stripped.startswith('#') and stripped not in uploaded_skus:
                    remaining_lines.append(line)
                else:
                    remaining_lines.append(line)
            
            # 写回文件
            with open(source_path, "w", encoding="utf-8") as f:
                f.writelines(remaining_lines)
        except Exception as e:
            self.log_signal.emit(f"移除已上传SKU失败 {source_path}: {str(e)}")

    def _read_shop_quota(self):
        """读取店铺限额文件，返回店铺名到剩余数量的映射"""
        import os
        
        shop_quota = {}
        quota_file = self.config.get("shop_quota_file", os.path.join(self.config["base_dir"], "店铺限额.txt"))
        try:
            if not os.path.exists(quota_file):
                self.log_signal.emit(f"⚠️ 店铺限额文件不存在: {quota_file}")
                return shop_quota
                
            with open(quota_file, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or '=' in line or ':' in line:  # 跳过空行和特殊格式行
                        continue
                    
                    try:
                        # 按"--"分割店铺名和数量
                        if '--' in line:
                            shop_name, quota_str = line.split('--', 1)
                            shop_name = shop_name.strip()
                            # 提取数字部分
                            quota_num = int(''.join(filter(str.isdigit, quota_str)))
                            shop_quota[shop_name] = quota_num
                    except Exception as e:
                        self.log_signal.emit(f"⚠️ 解析店铺限额行失败: {line}, 错误: {str(e)}")
                        continue
                         
            self.log_signal.emit(f"✅ 成功读取{len(shop_quota)}个店铺的限额信息")
        except Exception as e:
            self.log_signal.emit(f"❌ 读取店铺限额文件失败: {str(e)}")
            
        return shop_quota

    def _update_shop_quota(self, shop_name, upload_count):
        """更新指定店铺的剩余可上传数量"""
        import os
        
        quota_file = self.config.get("shop_quota_file", os.path.join(self.config["base_dir"], "店铺限额.txt"))
        try:
            if not os.path.exists(quota_file):
                self.log_signal.emit(f"⚠️ 店铺限额文件不存在，无法更新: {quota_file}")
                return False
                
            # 读取原文件内容
            with open(quota_file, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                
            # 写入更新后的内容
            updated = False
            with open(quota_file, 'w', encoding='utf-8') as f:
                for line in lines:
                    original_line = line.strip()
                    if not original_line or '=' in original_line or ':' in original_line:  # 保留空行和特殊格式行
                        f.write(line)
                        continue
                         
                    try:
                        if '--' in original_line:
                            current_shop_name, quota_str = original_line.split('--', 1)
                            current_shop_name = current_shop_name.strip()
                             
                            # 找到目标店铺
                            if current_shop_name == shop_name:
                                # 提取当前数量并减去上传数量
                                current_quota = int(''.join(filter(str.isdigit, quota_str)))
                                new_quota = max(0, current_quota - upload_count)  # 确保不小于0
                                 
                                # 构建新的行
                                # 保留原格式的非数字部分
                                non_digit_part = ''.join(filter(lambda x: not x.isdigit(), quota_str))
                                new_line = f"{shop_name}--{non_digit_part}{new_quota}\n"
                                f.write(new_line)
                                updated = True
                                self.log_signal.emit(f"✅ 更新店铺 '{shop_name}' 限额: {current_quota} → {new_quota}")
                            else:
                                f.write(line)
                        else:
                            f.write(line)
                    except Exception as e:
                        self.log_signal.emit(f"⚠️ 更新店铺限额行失败: {original_line}, 错误: {str(e)}")
                        f.write(line)
                
            if updated:
                return True
            else:
                self.log_signal.emit(f"⚠️ 未找到店铺 '{shop_name}' 的限额记录，无法更新")
                return False
                
        except Exception as e:
            self.log_signal.emit(f"❌ 更新店铺限额文件失败: {str(e)}")
            return False

    def _get_table_state(self):
        """获取当前表格状态用于比较"""
        try:
            # 找到表格元素
            table = self.browser.find_element(By.TAG_NAME, "table")
            # 返回表格的HTML内容作为状态标识
            return table.get_attribute("outerHTML")
        except Exception as e:
            self.log_signal.emit(f"获取表格状态失败: {str(e)}")
            return ""

    def _detect_success_via_script(self, expected_store_id, initial_table_state):
        """通过检测表格变化来判断上传是否成功"""
        import time
        
        wait_time = self.config.get("upload_wait_time", 120)  # 默认等待120秒
        check_interval = 5  # 每5秒检查一次
        start_time = time.time()
        consecutive_no_change = 0
        max_consecutive_no_change = 2  # 最多允许2次无变化
        
        while time.time() - start_time < wait_time:
            if not self.is_running:
                return False
                
            try:
                # 获取当前表格状态
                current_table_state = self._get_table_state()
                
                # 检查表格是否发生变化
                if current_table_state != initial_table_state:
                    # 表格有变化，认为上传成功
                    return True
                
                # 表格无变化，增加计数
                consecutive_no_change += 1
                
                # 如果连续几次页面无变化，尝试翻页
                if consecutive_no_change >= max_consecutive_no_change:
                    self.log_signal.emit("尝试定位翻页元素并检查是否需要翻页...")
                    next_page_clicked = False
                    
                    # 尝试所有可能的翻页XPath
                    pagination_xpaths = [
                        "//*[@id='dataTable_paginate']/ul/li[last()]/a",
                        "//*[contains(@class, 'pagination')]//li[last()]/a",
                        "//a[contains(text(),'下一页') or contains(@class, 'next')]"
                    ]
                    for pag_xpath in pagination_xpaths:
                        try:
                            next_page_button = self.browser.find_element(By.XPATH, pag_xpath)
                            # 检查按钮是否可点击（不是禁用状态）
                            if next_page_button.is_enabled() and next_page_button.is_displayed():
                                # 检查按钮是否有禁用的class（某些网站用class表示禁用）
                                button_classes = next_page_button.get_attribute('class') or ''
                                if 'disabled' not in button_classes and 'disable' not in button_classes:
                                    self.log_signal.emit(f"✅ 找到可用的翻页按钮，尝试点击...")
                                    next_page_button.click()
                                    time.sleep(2)  # 等待页面加载
                                    next_page_clicked = True
                                    consecutive_no_change = 0  # 重置连续无变化计数
                                    break
                            else:
                                self.log_signal.emit(f"按钮存在但不可用: {pag_xpath}")
                        except Exception as e:
                            # 忽略单个XPath查找失败
                            continue
                    
                    if not next_page_clicked:
                        self.log_signal.emit("ℹ️ 未找到可用的翻页按钮或已到达最后一页")
                    
                # 继续等待
                time.sleep(check_interval)
                elapsed = int(time.time() - start_time)
                remaining = wait_time - elapsed
                self.log_signal.emit(f"继续等待... 已等待{elapsed}秒，剩余{remaining}秒")
                
            except Exception as e:
                self.log_signal.emit(f"检测过程异常: {str(e)}")
                time.sleep(check_interval)
            
        # 超时处理
        self.log_signal.emit(f"❌ 超时未检测到表格变化（等待{wait_time}秒）")
        return False

    def _get_element_with_retry(self, by, value, max_retries=3, timeout=10):
        """带重试的元素查找"""
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
        import time

        for retry in range(max_retries):
            try:
                element = WebDriverWait(self.browser, timeout).until(
                    EC.presence_of_element_located((by, value))
                )
                return element
            except Exception as e:
                if retry < max_retries - 1:
                    self.log_signal.emit(f"元素查找失败，尝试重试 {retry+1}/{max_retries}")
                    time.sleep(2)
                else:
                    raise Exception(f"元素查找失败（已重试{max_retries}次）: {str(e)}")

    def _human_delay(self, min_sec=0.2, max_sec=0.5):
        """模拟人类操作延迟"""
        import random
        time.sleep(random.uniform(min_sec, max_sec))

    def _control_upload_speed(self):
        """控制上传速度，避免操作过快"""
        speed_control = self.config.get("speed_control", {})
        min_delay = speed_control.get("min_delay", 2)
        max_delay = speed_control.get("max_delay", 5)
        self._human_delay(min_delay, max_delay)

    def stop(self):
        """停止线程"""
        self.is_running = False


class ImageTranslationThread(QThread):
    """图片翻译线程，复用原始图片翻译模块逻辑"""
    log_signal = pyqtSignal(str)
    status_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int, str)

    def __init__(self, image_files, output_folder, src_lang, dest_lang, api_key, config, overwrite=True, save_original=False):
        super().__init__()
        self.image_files = image_files
        self.output_folder = output_folder
        self.src_lang = src_lang
        self.dest_lang = dest_lang
        self.api_key = api_key
        self.config = config
        self.overwrite = overwrite
        self.save_original = save_original
        self.is_running = True

    def run(self):
        try:
            # 导入优化的图片翻译模块 - 使用EasyOCR版本
            from 图片翻译模块_easyocr import OptimizedImageTranslator
            
            # 初始化翻译器并传入配置和语言设置
            translator = OptimizedImageTranslator(
                src_lang=self.src_lang,
                dest_lang=self.dest_lang,
                config=self.config
            )
            
            total_files = len(self.image_files)
            
            for i, file_path in enumerate(self.image_files, 1):
                if not self.is_running:
                    break
                    
                progress = int(i / total_files * 100)
                file_name = os.path.basename(file_path)
                self.progress_signal.emit(progress, f"翻译图片 {i}/{total_files}: {file_name}")
                self.status_signal.emit(f"正在处理: {file_name}")
                
                # 输出路径
                name, ext = os.path.splitext(file_name)
                output_path = os.path.join(self.output_folder, f"{name}_translated{ext}")
                
                # 检查是否需要跳过
                if not self.overwrite and os.path.exists(output_path):
                    self.status_signal.emit(f"已跳过（文件已存在）: {file_name}")
                    continue
                
                try:
                    # 使用优化的翻译器处理图片
                    result_img = translator.process_image(
                        input_path=file_path,
                        output_path=output_path,
                        show_preview=False  # 不显示预览以提高性能
                    )
                    
                    if result_img is not None:
                        self.status_signal.emit(f"已保存: {os.path.basename(output_path)}")
                        
                        # 保存原始图片（如果需要）
                        if self.save_original:
                            original_path = os.path.join(self.output_folder, f"{name}_original{ext}")
                            if not os.path.exists(original_path):
                                # 复制原始图片
                                import shutil
                                shutil.copy2(file_path, original_path)
                                self.status_signal.emit(f"已保存原始图片: {os.path.basename(original_path)}")
                    else:
                        self.status_signal.emit(f"处理失败: {file_name}")
                        
                except Exception as e:
                    self.status_signal.emit(f"处理失败 {file_name}: {str(e)}")
                    self.log_signal.emit(f"翻译图片失败 {file_name}: {str(e)}")

            self.progress_signal.emit(100, "图片翻译完成")
            
        except Exception as e:
            self.log_signal.emit(f"图片翻译线程失败: {str(e)}")

    def stop(self):
        """停止线程"""
        self.is_running = False


# ------------------------------
# 程序入口
# ------------------------------
if __name__ == "__main__":
    # 确保线程安全的UI更新
    # 通过Qt.QueuedConnection连接确保所有信号都在线程安全的方式下处理
    
    # 尝试导入正确的类型注册函数
    try:
        # 首先尝试通用的PyQt5导入方式
        from PyQt5.QtCore import QMetaType, Qt, qRegisterMetaType
        from PyQt5.QtGui import QTextCursor
        
        # 使用QMetaType注册QTextCursor类型
        meta_type_id = QMetaType.type("QTextCursor")
        if meta_type_id == 0:
            # 如果类型未注册，尝试通过字符串注册
            print("QTextCursor类型尚未注册，尝试注册...")
            try:
                # 尝试使用PyQt5的qRegisterMetaType函数
                qRegisterMetaType("QTextCursor")
                print("QTextCursor类型注册成功 (使用qRegisterMetaType)")
            except Exception as e1:
                print(f"使用qRegisterMetaType注册失败: {str(e1)}")
                # 尝试使用sip模块注册
                try:
                    from sip import registerType
                    registerType(QTextCursor)
                    print("QTextCursor类型注册成功 (使用sip.registerType)")
                except Exception as e2:
                    print(f"使用sip.registerType注册失败: {str(e2)}")
                    print("警告: 无法注册QTextCursor类型，可能会影响跨线程信号传递")
        else:
            print(f"QTextCursor类型已注册，ID: {meta_type_id}")
    except ImportError as e:
        print(f"导入类型注册相关模块失败: {str(e)}")
    
    app = QApplication(sys.argv)
    # 设置全局字体以确保中文显示正常
    font = QFont("SimHei")
    app.setFont(font)
    
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())
